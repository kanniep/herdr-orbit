![Orbit — violet viewfinder corners framing a mint spark on deep ink](assets/brand/Orbit-banner-v3.png)

# You direct. Your AI team delivers.

**Orbit** is a [Herdr](https://herdr.dev) mod for leading an AI team from idea to merge.
Pi-Bolt acts as tech lead, breaks work into tickets, runs devs in isolated worktrees and reviews
their changes. Product questions arrive as decision cards with trade-offs and a recommendation.

[Quick start](#quick-start) · [Tour](#tour) · [RSI](#rsi-workbench) · [Update](#update) · [Watch the video](https://youtu.be/hQsPNk3Fm7k) · [MIT license](LICENSE)

## What you get

- **One lead, parallel devs.** Pi-Bolt runs every agent; each dev works in its own Git worktree.
- **A Board you can steer.** Set priorities and dependencies, pause or resume tickets, send notes
  to running devs and ask for report-only investigations.
- **Product decisions in context.** Answer decision cards or delegate product choices to the lead.
  Merge and push approvals stay separate.
- **Review in the workspace.** Watch dev terminals, inspect changed files and line counts, edit
  files and follow GitHub CI.
- **Control over integration.** Choose **Ask** before merges, **Local** for local merges or **Push**
  to also push reviewed work. **I'm away** runs a bounded session of selected tickets.
- **Continuity.** Project memory, tickets and a shared handoff carry context across restarts.
- **Overnight self-improvement (RSI).** With `rsi.toml`, the RSI workbench runs a budgeted search
  against a frozen referee, archives elites with an optional Lockbox check and promotes a winner
  to a branch.

Orbit is free and [open source](LICENSE). Agents use your Pi-Bolt account and plan.

## Requirements

- [Herdr](https://herdr.dev), with `herdr-app` and `hc`, in a **local** Herdr space. Remote spaces are not supported.
- macOS or Linux (Windows only through WSL, untested), Git 2.31+, Bash and Python 3.9+ (`python3`).
- [Pi-Bolt](https://github.com/opensec-git/Pi-Bolt) (`pi-bolt`), installed and signed in.
- A Git project. Orbit can run outside Git after you confirm it.

The lead and each dev use separate Pi-Bolt sessions, so parallel work can consume plan limits faster.

> [!IMPORTANT]
> **Agents run with your Pi-Bolt setup and without a sandbox.** Orbit starts Pi-Bolt with
> `--herdr-pi` and inherits `~/.pi/agent/settings.json` (TUI mode, extensions, packages, skills,
> `trust.json`). Use projects you trust. Agents can edit files and access the network. Orbit
> reads local Pi-Bolt session files to show status, tokens and cost.

## Quick start

### 1. Install

One-liner (clones to `~/.local/share/herdr-orbit` so self-updates work; re-run to update):

```bash
curl -fsSL https://raw.githubusercontent.com/kanniep/herdr-orbit/main/scripts/bootstrap.sh | bash
```

Forward `install.sh` flags after `--` (e.g. `| bash -s -- --with-sawtooth`). Set `ORBIT_DIR`, `ORBIT_REPO` or `ORBIT_REF` to override defaults.

Or clone manually:

```bash
git clone https://github.com/kanniep/herdr-orbit.git
cd herdr-orbit
./install.sh
```

The installer checks Herdr, `hc`, Git and Python, adds **Orbit** to Herdr's **New tab** menu and
copies the tools to `~/.local/bin`. Pass `--with-sawtooth` to configure `pi-sawtooth` compaction
and memory in Pi-Bolt. Run `./install.sh --help` for all options.

### 2. Open the tab

In your project's Herdr space, choose **New tab → Orbit** and keep the tab on screen while it
sets up. If the lead exits or a shell prompt appears, click **Start lead**. If the space is not a
Git project, open one or click **Start anyway**. The lead receives a short role prompt through
`--append-system-prompt`, reads `LEAD.md`, runs `orbit-dev lead-sync --ack`, then loads
`orbit-dev context` and the handoff.

### 3. Ask for something

Try a small change in the lead terminal:

> Have a dev add a short overview to README.md. Check it against the code and show me the changes before merging.

The lead opens a ticket, creates a worktree and starts a dev. Click the **Dev 01** card to watch it
work and **← Devs** to return. When it finishes, **In review** lets you inspect the branch in
**Inspector → Files**.

### 4. Approve the merge

The lead reviews the work, reruns checks and reports back. Ask for changes or approve:

> Merge the README change locally. Don't push.

## Tour

[RECIPE.md](RECIPE.md) describes every screen in detail; [CONTRACT.md](CONTRACT.md) covers CLI and file formats.

### Orbit tab

- **Bar:** **Overview**, **Board**, **Decisions** and **RSI**; update status; **Side panel**; **Settings**; **⋯** (Settings, Layout, Exit). The second row has branch, notices, dev count, **Start lead**, **Integration**, **Decisions** menu, **I'm away** and **New ticket**.
- **Tech lead / Dev team:** terminal or **Brief** view, model, effort, context and cost; type a message and press Enter or **↑**. Dev cards show engine, state, task and context; click for a terminal. **Needs lead** means waiting for an answer.
- **Inspector:** **Files** shows changed files and `+`/`−` counts with **Uncommitted** filtering and the editor (**Ctrl+S**, **Ctrl+F**, **Ctrl+G**); **Tickets** shows ticket details.

Orbit follows the active project across repositories.

### Board, decisions and away

Add tickets with **+ New** / **+ New ticket**. Statuses are `backlog`, `todo`, `doing`, `blocked`, `review`, `done` and `canceled`. **Board** and **List** share filters, **Show done** and the editor, where you **Pause**, **Resume**, **Force now** or close work. With a dev limit, **3/4 devs** shows slot use and ready tickets wait with **waiting for a dev slot**. **Wake on events** rechecks finished devs, answers, cleared dependencies and idle tickets. Add notes with **+ Note** or `orbit-dev note <slug> "..."`.

**Follow GitHub CI** in **Settings → Tech lead** tracks pushed SHAs and PR heads via `gh`; ask the lead to handle GitHub issues. **I'm away** runs selected ready **Dev**/**Lead** tickets until a deadline with a live-dev cap, keeping integration and Decisions settings and skipping investigations, then reports a **Return summary**. **Kind → Investigation** produces a report-only diagnosis or plan; **Implement** converts it to a change.

**Decisions** / **To decide** lists open questions and unreviewed lead choices; answer with options, notes or **Text only**, or **+ Decision**. Projects start at **Integration: Ask** with decisions off; presets are **Cautious**, **Product** and **Free**, covering product/technical choices and **Sensitive** actions (secrets, spending, external data, Git history, public actions). **OK** reviews a choice; **Revert** opens a linked follow-up ticket. Existing `integration: "auto"` projects keep **Push** plus product and repository permissions unless disabled.

### RSI workbench

**RSI** opens **Orbit RSI** in its own Herdr tab. Without `rsi.toml` or `rsi.json`, **Initialize rsi.toml** scaffolds `rsi.toml` and `referee/grade.py`. **Preflight** runs lint, host pinning, a `referee/**` tamper self-test, a no-op baseline and optional oracle. **Start overnight run** runs `orbit-rsi run --bg`; **Stop gracefully** writes `stop.flag`, **Kill now** also sends SIGTERM to the recorded pid. The workbench shows status, modes, harness version, budget, iterations, best score, **Archive Elites** (**Promote** to `rsi/overnight`, optional **Lockbox** badge), **Model Bandit ROI**, **Outer-Loop Harnesses** (**Rollback**) and the last 15 `results.tsv` rows, polling `orbit-rsi dashboard --root <folder> --json` every 2.5 s.

CLI: `orbit-rsi init | lint | preflight | run | status | report | dashboard | stop | kill | promote <run-id> <elite-id> [--branch] | harness list|rollback [version]`; `run` accepts `--budget`, `--hours`, `--iters`, `--headless`, `--skip-models`, `--bg`, `--json`. The referee evaluates a candidate patch in a temporary `git archive` copy (no `.git`) with `RSI_CANDIDATE_DIR`, `RSI_BASE_DIR`, `RSI_RUN_ID`, `RSI_ITER`, `RSI_PARENT_ID`, `RSI_MODE` and `RSI_ARCHIVE_SIGNATURES`, printing a JSON verdict. Host pins under `$HERDR_APP_HOME/data/orbit/rsi/<slug>-<hash>/` are verified each evaluation; cost, timeout, failure and `stop.flag` breakers stop the worker, and each trial uses an isolated `pi-sawtooth` overlay seeded with active durable `MUST` rules only. See [the RSI contract](CONTRACT.md#recursive-self-improvement-rsi-orbit-rsi).

### Settings, memory and exit

**Settings** opens from the bar, **⋯** or the lead ⚙. **Accent color** and **Orbit layout** apply globally; agent settings, **Project tag** and **Auto issue** apply per project. Set model/effort (`pi-bolt --list-models`), **Wake on events**, **Integration**, dev model/effort and **Max concurrent devs**. **Save** keeps the lead running; **Save and restart lead** restarts it when idle. A launcher warning means a script or mise task dropped arguments; forward them with `exec pi-bolt "$@"`. **Auto issue** is off by default and can file filtered public reports to [Orbit’s issue tracker](https://github.com/kanniep/herdr-orbit/issues) using `gh`.

**Exit** via **⋯ → Exit** lists running agents and worktrees with uncommitted or unmerged changes. Worktrees, branches, tickets, decisions, runs, `learned.md` and settings remain; active dev tickets move to **review** with a **Dev stopped** comment. Reopen in the folder and click **Start lead** to resume.

The lead runs `orbit-dev context` at startup and after restarts. Keep `.orbit/` out of Git and secrets out of `lead-state.md`, `learned.md` and `tickets.json`. Durable facts live in `pi-sawtooth` (`~/.pi/agent/memory`, plus optional `.pi/LEDGER.md`). Each dev worktree runs with an isolated overlay under `$HERDR_APP_HOME/data/orbit/dev-sawtooth/<root-hash>-<worktree-hash>/` seeded with active durable project and `_global` facts and background sync disabled, so dev handoffs do not pollute lead memory. Context shows active project memory entries (session snapshots excluded, superseded slot or title revisions collapsed, up to 12), legacy `.orbit/memory.md`, and global/repository instructions; set `"shared_instructions": ["~/rules.md"]` in `data/orbit/config.json` to replace defaults, or `[]` to omit. See [the context contract](CONTRACT.md#shared-lead-context).

## Safety and control

- **Isolation:** each dev works in `.orbit/worktrees/<slug>` on `orbit/<slug>` and commits
  only there. Your working files stay untouched until merge.
- **Review and changes:** the lead reads every diff, reruns checks, merges into the branch checked
  out when the task started, and asks before deleting repo files or user data, editing migrations,
  CI/workflows, manifests or lockfiles, or adding dependencies unless delegated.
- **Escalation and approvals:** blocking questions go on the Board; production deployments need
  explicit approval or **Public actions**. Orbit has no separate permission modes and inherits
  Pi-Bolt settings and `trust.json`. Use projects and tasks you trust.
- **Privacy:** **Follow GitHub CI** reads check runs via `gh`; **Auto issue** can publish reports
  via `gh`. Other network calls are update checks against your Orbit clone's Git remote. Orbit
  reads local Pi-Bolt session files, settings and model catalog, and never reads out tokens.

## Update

### Upgrading from an earlier install

Installed before the project was called Orbit? Follow [the upgrade guide](docs/UPGRADING.md)
**before pulling**.

### Getting updates

Orbit checks for releases after startup and hourly. When **Update to v…** appears, commit or stash tracked changes and click it; hover for release notes. The button fetches upstream, advances the clone and reinstalls with saved options, waiting for other installations and pending messages. Updating leaves agents running; click **Restart lead** when idle for a new startup prompt.

**Copy installs** swap mod and playbook directories after verifying files; if the filesystem cannot swap, the update stays staged while sessions run or status is unclear. `./install.sh --rollback` restores the previous copy after checking for later edits. **Linked installs** defer a pull while a lead or dev is busy, a notification is pending or status is unclear. **Lead outdated** / **Lead hasn't read the playbook** badges send one idle reminder; click for **Tell it to re-read** or **Restart lead**. From the command line, run `orbit-update apply` (or `./install.sh --update` from your clone) to fast-forward and reinstall with saved options; run `orbit-update check --max-age 0` to check first. Versions before 0.1.3 update by hand with `git pull --ff-only && ./install.sh`.

<details>
<summary>Install locations, backups and automatic updates</summary>

The installer adds the Herdr extension, **New tab** entry, editor shortcuts and lead instructions, and copies tools to `~/.local/bin` unless `--no-bin` is set. Data lives in `~/.config/herdr-app/data/orbit/`; `install.json` records files and `backup/` holds edited files. If it reports a conflict with files it did not install, inspect the paths, then run `./install.sh --backup`. `./install.sh --hooks` reinstalls after a Git pull; `--no-hooks` disables it.

</details>

## Uninstall

Run `./install.sh --uninstall` from your clone. It removes installed files and menu entries you
haven't changed and turns off this clone's update hooks. Settings, tickets, backups and edited files
stay.

## Troubleshooting

- **Orbit is missing from New tab:** search for **Orbit** in Herdr's command palette. If
  installed from the Herdr gallery, also run `./install.sh` from a clone.
- **The installer warns that pi-bolt is missing:** install Pi-Bolt and ensure `pi-bolt` is on
  `PATH`, or set `ORBIT_PI_BOLT` or `"pi-bolt"` in `config.json`, then restart the lead.
- **A dev card says Needs lead:** click it to see the prompt. If a ticket shows **dev stopped**, ask
  the lead to check the run.
- **Panes are missing or sized oddly:** choose **⋯ → Layout** to recreate missing panes and reset sizes.

## Develop and test

Run `./install.sh --link` to run Orbit from your checkout; repeat after edits to reload. The bar, `orbit-dev lead-sync` and updates follow `VERSION`. `--link` installs a `commit-msg` hook for all worktrees unless `core.hooksPath` is set. When changing `mods/orbit/`, `install.sh`, `hooks/` or `migration/`, stage `README.md` or explain with a trailer such as `Docs: internal refactor, no visible change`. Merges and `release: v…` commits are exempt.

```bash
./install.sh --check
python3 -m pytest -q -n auto tests
node --test tests/*.mjs
```

Without global pytest: `uv run --no-project --with pytest --with pytest-xdist python -m pytest -q -n auto tests`. See [RECIPE.md](RECIPE.md) for UI, [CONTRACT.md](CONTRACT.md) for CLI/formats and [docs/BRAND.md](docs/BRAND.md) for brand assets.

### UI sandbox

`scripts/ui-sandbox start` opens a separate Herdr window with a private home under `/tmp/orbit-ui-sandbox`, a sample "acme-shop" project, worktrees, ~25 tickets and stand-in agents on Pi-Bolt that call no model, using its own `HOME` and fake `pi-bolt`. Run `scripts/ui-sandbox view list|board|files`, `open settings|form|tickets|board`, `size narrow|wide|demo`, `shot <file>` and `stop`; set `ORBIT_UI_SANDBOX` for another path and keep it through `stop`. See `scripts/ui-sandbox --help` and `env`.

## Versioning

Run `scripts/check-release` locally to check tracked commands, migration files, brand assets,
previews and historical names. On each push to `main`, the
[Release workflow](.github/workflows/release.yml) checks the distribution, bumps the patch version in
`VERSION`, adds commit subjects to [`CHANGELOG.md`](CHANGELOG.md) and tags `vX.Y.Z`. Pull `main`
afterwards. For a minor or major release, set `VERSION` in your commit or pull request.

## License

[MIT](LICENSE)
