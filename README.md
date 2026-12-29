![Orbit — violet viewfinder corners framing a mint spark on deep ink](assets/brand/Orbit-banner-v3.png)

# You direct. Your AI team delivers.

**Orbit** is a [Herdr](https://herdr.dev) mod for leading an AI coding team from idea to merge.
[Pi-Bolt](https://github.com/opensec-git/Pi-Bolt) acts as tech lead—breaking work into tickets, running parallel devs in isolated Git worktrees, reviewing diffs, and surfacing product questions as decision cards.

[Quick start](#quick-start) · [Workspace](#workspace) · [Safety](#safety) · [Update](#update--uninstall) · [Docs](#docs) · [Video](https://youtu.be/hQsPNk3Fm7k) · [MIT](LICENSE)

## Why Orbit

- **One lead, parallel devs.** Each dev runs in its own Git worktree (`.orbit/worktrees/<slug>`) so your working tree stays clean until merge.
- **Board & decisions.** Track tickets, priorities, dependencies, and blockers. Answer product questions with trade-offs and a recommendation, or delegate them to the lead.
- **In-tab switching.** Switch between **Overview**, **Board**, **Decisions**, and **RSI** inside one Orbit tab—no tab sprawl.
- **Built-in review & CI.** Inspect dev terminals, diffs, files, and GitHub CI status without leaving the workspace.
- **Configurable autonomy.** Choose **Ask**, **Local**, or **Push** integration; run bounded **I'm away** sessions or overnight **RSI** self-improvement loops (`rsi.toml`).

## Requirements

- [Herdr](https://herdr.dev) (`herdr-app` + `hc`) in a **local** space (remote spaces are not supported)
- macOS or Linux, Git 2.31+, Bash, Python 3.9+
- [Pi-Bolt](https://github.com/opensec-git/Pi-Bolt) (`pi-bolt`), installed and signed in
- A Git repository (non-Git folders require confirmation)

> [!IMPORTANT]
> **No sandbox.** Agents inherit your Pi-Bolt settings (`~/.pi/agent/settings.json`, extensions, `trust.json`), can edit files and use the network, and consume your Pi-Bolt plan across parallel sessions. Use Orbit only on projects you trust.

## Quick start

**1. Install** (clones to `~/.local/share/herdr-orbit`; re-run to update):

```bash
curl -fsSL https://raw.githubusercontent.com/kanniep/herdr-orbit/main/scripts/bootstrap.sh | bash
```

Or clone manually and run `./install.sh` (see `./install.sh --help` for options).

**2. Open Orbit** — in your project's Herdr space, select **New tab → Orbit**.

**3. Give the lead a task** — type a request in the Tech Lead terminal:

> Have a dev add a short overview to README.md. Review it against the code and show me the changes before merging.

The lead creates a ticket, spawns a dev in a worktree, and reviews the result. Click a dev card to watch live or inspect changes in **Inspector → Files**, then approve the merge.

## Workspace

| View | What it does |
| --- | --- |
| **Overview** | Tech lead terminal/brief, live dev cards, and **Inspector** (changed files, editor, tickets). |
| **Board** | Kanban & list views, ticket editor, dev slot limits, **I'm away** runs, and GitHub CI tracking. |
| **Decisions** | Open product questions, lead decision log (**OK** / **Revert**), and autonomy presets (**Cautious**, **Product**, **Free**). |
| **RSI** | Overnight self-improvement workbench (`rsi.toml`): preflight, budgeted runs, elite archive, and branch promotion. |

Open **Settings** from the top bar for accent color, layout, models/effort, concurrency limits, and integration mode. Use **⋯ → Exit** to stop agents cleanly while preserving worktrees, tickets, and state.

## Safety

- **Isolation:** Devs commit only on `orbit/<slug>` worktrees; the lead reviews every diff and reruns checks before merging.
- **Approvals:** Merges default to **Ask**; destructive changes, deployments, and sensitive actions escalate unless explicitly delegated.
- **Privacy:** Only **Follow GitHub CI** and opt-in **Auto issue** call `gh`; otherwise Orbit only checks your clone's Git remote for updates and reads local Pi-Bolt session metadata.

## Update & uninstall

- **In-app:** Click **Update to v…** in the Orbit bar when available (agents stay running).
- **CLI:** Run `orbit-update apply` or `./install.sh --update` (from pre-Orbit installs, read [docs/UPGRADING.md](docs/UPGRADING.md) first).
- **Uninstall:** Run `./install.sh --uninstall` from your clone (preserves settings, tickets, and backups).

<details>
<summary><strong>Troubleshooting</strong></summary>

- **Orbit missing from New tab:** Search **Orbit** in Herdr's command palette, or re-run `./install.sh`.
- **`pi-bolt` not found:** Add `pi-bolt` to `PATH` or set `ORBIT_PI_BOLT` / `"pi-bolt"` in `~/.config/herdr-app/data/orbit/config.json`.
- **Dev card shows Needs lead:** Click it to view the prompt.
- **Panes missing or mis-sized:** Run **⋯ → Layout** to reset the layout.

</details>

<details>
<summary><strong>Develop & test</strong></summary>

Link your checkout with `./install.sh --link` (re-run after edits to reload):

```bash
./install.sh --check
./scripts/check-release
node --test tests/*.mjs
uv run --no-project --with pytest --with pytest-xdist python -m pytest -q -n auto tests
```

Launch an isolated demo workspace without calling real models via `scripts/ui-sandbox start` (see `scripts/ui-sandbox --help`).

</details>

## Docs

- [RECIPE.md](RECIPE.md) — UI screens and interactions
- [CONTRACT.md](CONTRACT.md) — CLI tools, RSI spec, and file formats
- [docs/UPGRADING.md](docs/UPGRADING.md) — migrating from earlier installs
- [docs/BRAND.md](docs/BRAND.md) — brand assets

## License

[MIT](LICENSE)
