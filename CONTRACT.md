# Orbit contracts (v3)

Every part of Orbit (the Herdr mod, `orbit-dev`, `orbit-status`, the lead instructions)
agrees on what is below. Change a contract here first, then every reader and writer. Orbit
runs one engine: Pi-Bolt (`pi-bolt`, display **Pi-Bolt**) for both the lead and every dev.

## Runtime and migration

The commands in `mods/orbit/bin` run from the mod or the shell. The lead reads its playbook from
`LEAD.md` (installed under `data/orbit/lead`) and receives a minimal role prompt from
`lead-prompt.md` through `--append-system-prompt`; the two files are never concatenated. The only
message prefix is `Orbit: `. Only explicit user actions carry authority. See
[the runtime contract](docs/MIGRATION.md#runtime-contract) for labels, stores and launch identity.
The installer publishes schema 3 and the project gate under `data/orbit/migration`. The gate runs
before project use, including headless requests. The home transition requires a verified preparation,
an explicitly selected local core and a closed window. See [the upgrade instructions](README.md#update).
Only the migration package interprets previous names.

Use `ORBIT_PI_BOLT`, `ORBIT_BIN`, `ORBIT_DEBUG`, `ORBIT_NO_AUTO_UPDATE` or
`ORBIT_UI_SANDBOX`. Pi-Bolt reads its own agent folder from `PI_CODING_AGENT_DIR`
(default `~/.pi/agent`).

## Roles and engines

- **Lead**: the one session the user talks to. It splits the work, briefs devs, answers their questions,
  reviews, integrates, and only asks the user what belongs to the user. Engine: `pi-bolt`.
- **Devs** run in individual worktrees. Engine: `pi-bolt`. Both roles use the same Pi-Bolt engine key.

Every launch passes `--herdr-pi` and inherits Pi-Bolt's own `~/.pi/agent/settings.json` (TUI mode,
extensions, packages, skills, and `trust.json`), then adds `--model <id>` and
`--thinking <off|minimal|low|medium|high|xhigh|max>` when set. A fresh session passes
`--session-id <uuid>`; a resume passes `--session <uuid>`. The lead passes
`--append-system-prompt <lead-prompt.md text>` and devs pass a one-line non-interactive worker note.
A flag already present in the base command is never duplicated; a model, thinking, session or
append-system-prompt flag there is replaced.

The base command resolves in this order: `$ORBIT_PI_BOLT`, `config.json`
`projects[<root>]."pi-bolt"`, the longest matching `config.json` `rules[].prefix` entry, the
top-level `config.json` `"pi-bolt"`, then the bare `pi-bolt` command. Command strings use shell
word splitting (`shlex`); leading `VAR=value` words become `env VAR=value` for `hc run` with `$VAR`
and `~` expanded.

## Settings: `$HERDR_APP_HOME/data/orbit/` (default `~/.config/herdr-app/data/orbit/`)

Herdr's persistent shared key `orbit.accent` stores a single `#RRGGBB` string for all projects.
Settings applies valid colors immediately, independently of project Save and Cancel. Missing or invalid
storage uses the original orange (`#FF7952`). Only the displayed shades vary with appearance.

`config.json` (hand-written, optional): defaults.

```json
{
  "pi-bolt": "pi-bolt",                                   // base command override
  "rules": [{ "prefix": "~/work", "pi-bolt": "mise x -- pi-bolt" }],
  "projects": { "/abs/root": { "pi-bolt": "…" } },
  "roles": { "lead": "pi-bolt", "dev": "pi-bolt" },
  "models": { "pi-bolt": ["provider/model"] },
  "shared_instructions": ["~/rules.md", "docs/preferences.md"]
}
```

- `roles` sets defaults until Settings saves them; legacy engine keys (such as `claude` or `codex`)
  in `config.json` or `state.json` are accepted on read and coerced to `pi-bolt`, dropping legacy
  engine-specific `model`/`effort` defaults so old model IDs are never passed to Pi-Bolt.
- `models` optionally pins model IDs. After **Default**, Settings shows those IDs in config order,
  then the remaining live choices, then any unlisted saved ID. Each entry must be an array of strings.
  Invalid lists pause the lead with `Invalid model list in config.json`.
- `shared_instructions` optionally replaces the instruction paths in `orbit-dev context`.

`state.json` holds the settings for each project's main checkout. A subdirectory and a linked worktree share
the main checkout's settings, command overrides and dev list. Launch in the original folder while
working in its repository. When following a different repository, launch in its main checkout.
Outside Git, the folder is the project. Automatic launch and recovery there require an explicit
**Start anyway** in the bar for this tab. The normal shell verification still applies.

Settings → **Project tag** stores `projects[<root>].tag` in the same local `state.json`.
Only `work` and `personal` show a label in the Overview and Board bars. Missing or unknown
values show no label. Selecting **None** clears the tag. It has no effect on project behavior.

The mod accepts missing settings files. An unreadable file, invalid JSON or invalid role settings pause lead
launches and restarts and show an error. Start lead retries the read after a repair. Settings merges edited
fields into the current project and reports conflicting edits. A final expected-text check protects the write.

```json
{
  "projects": {
    "/abs/root": {
      "lead": { "engine": "pi-bolt", "model": "", "effort": "",
                "integration": "ask", "decisions": { "product": true, "conflicts": false } },
      "dev":  { "engine": "pi-bolt",
                "agents": { "pi-bolt": { "model": "", "effort": "high" } },
                "max_concurrent": 2 }
    }
  }
}
```

- Both roles run `pi-bolt`. Saved legacy engine keys are ignored and normalized to `pi-bolt`.
- `lead.integration` controls delivery of reviewed work. **Ask** (`ask`) waits for the user's go.
  **Local** (`merge`) merges green work into the task's base branch and reports unpushed work.
  Never ask about pushing or push at Local unless the user requests a push. **Push** (`push`)
  also pushes the tested branch. Decisions apply independently at every level.
  The bar saves immediately through the same guarded write as **Settings → Lead → Integration**.
  Its button has one icon per level: Ask a shield, Local a merge, Push an upward arrow.
  The lead reads `orbit-dev integration` before each integration without restarting.
  A missing, invalid or unreadable level means `ask`.
- Read integration and decisions only from `projects[<root>].lead` in `state.json`.
  Read a project's legacy `auto` as `push` with missing `product` and `repo_changes` set to true.
  Preserve explicit values and other keys. Write the converted values on the project's
  next save, even for an unrelated edit. Leave other projects untouched.
- `dev.agents` stores Pi-Bolt's settings independently of permission to launch it. Settings writes
  engine fields only under `dev.agents["pi-bolt"]`, preserving unknown fields. On first save, seed a
  missing default entry from legacy `dev.model` and `dev.effort`.
- Empty `model` or `effort` leaves that choice to Pi-Bolt. Settings takes effort levels from the
  selected model or the engine catalog (`off`, `minimal`, `low`, `medium`, `high`, `xhigh`, `max`).

### Lead decisions per project

`state.json` → `projects[<root>].lead.decisions` is an optional object of booleans. Like
`integration`, it has no `config.json` default. Treat a missing or invalid object as empty.
After legacy conversion, missing keys, explicit false and non-booleans mean off. Ignore unknown
keys. **Cautious** disables all keys, **Product** enables only `product` and **Free** enables every
key, including sensitive ones.

| The lead decides alone | When on |
|---|---|
| `product` | Choose visible behaviour and trade-offs within the request. |
| `conflicts` | Send a rebase round to the dev or rebase unpublished dev commits locally. |
| `missing_checks` | Record unavailable local checks and integrate only if every runnable suite passes. |
| `investigations` | Implement the lead's verified recommendation as a separate change. |
| `closures` | On cancellation or closure before merge, stop the dev and keep the worktree and branch unmerged. Never discard work. |
| `dependencies` | Remove a canceled dependency or adapt the waiting ticket within scope. |
| `scope` | Choose the narrowest interpretation that satisfies the request. |
| `repo_changes` | Delete repo files or user data, edit migrations, CI or workflow files, manifests or lockfiles, or add dependencies. Flag each change on the ticket. |
| `followups` | Put the lead's own follow-ups in `todo` and dispatch when ready. Leave the user's backlog alone. |

| Sensitive | When on |
|---|---|
| `secrets` | Create, change or use credentials, tokens, keys or accounts. |
| `money` | Spend on paid APIs, cloud services or unusually long runs. |
| `external_data` | Change or delete data outside the repo, including shared database migrations. |
| `git_history` | Force push, rebase pushed commits or delete remote branches. |
| `public` | Publish, deploy to production, post or open issues or PRs on other repositories. |

The lead checks every applicable key before deciding. For enabled choices it records its
recommendation with `--decided-by-lead`. For actions it adds a `Flagged:` ticket comment.
Never include secret values. For disabled categories use a waiting Board
decision and continue unrelated work. These settings never extend the request, change
integration permissions or override explicit user actions, assignments, waits or away mandates.
Within those bounds, an enabled choice must never be put back to the user on the Board or
in chat. Choose the safest option satisfying the request and flag risks even if irreversible.

With `repo_changes` off, ask on the Board unless explicitly approved. Sensitive keys
still apply, including `external_data` for operations on shared databases.

### Concurrent devs per project

Settings → Devs → **Max concurrent devs** writes `projects[<root>].dev.max_concurrent` in
`state.json` as a positive safe integer. Clearing the field removes the key. Missing, null or
`""` means unlimited. There is no config default or launch override.
An unreadable state or invalid limit prevents a new launch (exit 1).

`orbit-dev start` and `run` check the current limit under `dev-number.lock`, using the same
live project terminals as number allocation. Each dev, including a starting, idle, blocked or
unnumbered dev, holds one slot until its terminal exits. Reusing the verified live slug costs no
extra slot. Lowering the limit never stops a dev. Dry runs skip admission. At capacity a new
launch exits **75** before removing or creating a terminal, sending a brief or updating tickets.

The bar, Dev Team and Board show live devs against the limit. At capacity the Board marks
unpaused `todo` tickets assigned to a dev with no `waiting_on` and no live dev of their own as
**waiting for a dev slot**. Imported, unsent requests keep **not sent**. This hint is computed
from current capacity. The lead records the refusal in a comment and rechecks ready tickets
when a dev exits. Neither the hint nor the comment authorizes work.

## Install: `install.sh` and its manifest `data/orbit/install.json`

`install.sh` puts `mods/orbit` → `$HERDR_APP_HOME/mods/orbit`, `mods/orbit/lead` →
`data/orbit/lead`, `migration/` → `data/orbit/migration`, and (unless `--no-bin`)
`mods/orbit/bin/orbit-*` → `$ORBIT_BIN` (default `~/.local/bin`: a convenience for the
user's shell; the mod runs its tools from its own folder). `--link` symlinks instead of copying. It
merges one `programs.orbit` entry into `programs.json` and a `"mod:orbit"` section into
`keys.json`. The menu runs the absolute path of the mod's `bin/orbit-open` with `--menu`. For a
Herdr home other than `~/.config/herdr-app`, it appends `--home` and the absolute home path as
separate arguments. Herdr terminals can start without `HERDR_APP_HOME`.

- **Before any change** it checks `herdr-app`, `hc`, `git`, `python3` ≥ 3.9, runs `herdr-app check`,
  reads both JSON files (invalid JSON or a non-object stops it), and plans every path. Destinations
  that overlap the checkout are refused. If `pi-bolt` is not found, it warns and still completes.
- **Ownership** is the manifest: a path is replaced only if the manifest lists it unchanged (or it
  already holds exactly what would be installed). A listed path changed since is copied to
  `data/orbit/backup/<stamp>/` first. An unlisted path is refused (exit 1, nothing changed) unless
  `--backup` copies it there. An `install.json` without `files` (installers before the manifest) makes
  the standard destinations Orbit's: links are replaced, copies backed up. Replacements are staged
  on the destination filesystem. JSON files are written through a temp file + rename (a symlinked file
  keeps its link, its target is replaced, its mode kept), and only if their content changes.
- **JSON entries**: in `programs.orbit` only Orbit's keys are set, and only those still holding
  what Orbit wrote last (other fields and your edits stay); `mod:orbit` keys are set only while
  absent or unchanged.
- **Pruning**: listed paths no longer installed are removed if unchanged, otherwise left in place and
  dropped from the manifest. Legacy skill files and account links from older installs are retired
  through the same ownership checks and never recreated.
- For `programs.json` and `keys.json`, the installer records `created: true` when it creates a file or
  finds a regular file containing only an empty JSON object (`{}` with optional whitespace). The
  installer updates symlink targets but never marks a symlinked file as created or deletes the link or
  its target.
- `--uninstall` removes the listed unchanged paths, the unchanged JSON entries, empty legacy skill
  folders, the manifest and this checkout's hooks. It deletes a regular `programs.json` or `keys.json`
  only if the resulting object is empty and the manifest records `created: true`. Older manifests
  without `created` leave those files in place. It keeps `config.json`, `state.json`, tickets,
  backups, changed files and the gpui-shell cache from `herdr-app check`.

```json
{
  "schema": 3, "version": "0.1.0", "commit": "<full Git OID>", "commit_date": "2026-12-17T13:45:00+01:00", "dirty": false,
  "mode": "copy", "installed_at": 1797497030,
  "options": { "bin": true },
  "destinations": { "bin": "/abs/bin" },
  "rollback": ".publish-…",
  "created": { "programs.json": true, "keys.json": false },
  "files": [{ "path": "/abs/dest", "label": "bin/orbit-dev",
              "fp": { "kind": "file", "digest": "<sha256>+x" } }],
  "json": { "programs.json": { "name": "Orbit", "…": "…" }, "keys.json": { "ctrl-s": "orbit.save" } }
}
```

For a copy, the installed version is the manifest's `version`. For a link, read `VERSION` in the
source checkout and fall back to the manifest if no valid `X.Y.Z` can be read. The manifest
remains a snapshot of the last install.

**Publication during use.** Installer, automatic reinstall and updater take an exclusive advisory
lock on `data/.orbit-install.lock`, then `data/orbit/install.lock` before reading installation
state. Keep it through the pull, publication and hook writes. Nested installs inherit the locked
descriptor. Save absolute `destinations.bin`. Recover older paths from consistent manifest entries.

Verify staged fingerprints before publication. Keep the mod outside `mods/` while staging.
Swap existing mod and mirrored lead directories atomically on macOS and Linux where supported.
Other files and links use atomic replacement. Each pathname stays available independently.
If exchange is unavailable, two renames are allowed only after confirming no live Orbit
session. Otherwise retain staging and defer. Verify published paths before committing the
manifest. `./install.sh --rollback` restores the previous copy payload and version metadata
after checking for intervening edits. Preserve settings, queues, hook choices and JSON
customizations. When rollback removes a newly introduced skill, retire only unchanged managed links
to it and remove its directory only if empty. Identical reruns preserve the previous payload.
The rollback directory contains `previous.json` with release metadata and ordered changes.
Each numbered item holds the displaced payload for that zero-based index. On failure, restore
already published paths only if they still match the attempted update. Keep the staging directory
for inspection. Retire the last verified rollback after a successful replacement or rollback. The
checkout and Git hook baseline remain at the pulled revision.

**README check**. Only `--link` installs `hooks/commit-msg-docs` as `commit-msg` for the clone and
all its worktrees. It skips installation when `core.hooksPath` is set. An existing hook moves to
`commit-msg.pre-orbit` and runs first with its arguments and stdin. A failure stops the commit.
Staged changes to `install.sh` or under `mods/orbit/`, `migration/` or `hooks/` require a staged
change to `README.md` or a non-empty `Docs:` trailer, except for merges (`MERGE_HEAD`) and subjects
starting with `release: v`. `--no-hooks` controls auto-update only. `--uninstall` removes the
unchanged wrapper and restores the original.

**Auto-update** is opt-in per checkout: `--hooks` installs `hooks/auto-update` as `post-merge`,
`post-checkout` and `post-rewrite` (an existing hook is kept as `<name>.pre-orbit`, run first with
its arguments and stdin; its exit status is the wrapper's) and writes `<gitdir>/orbit-install`
(NUL-separated: `orbit-hooks-3`, last installed commit, mode, `yes|no` bin, the destinations).
On a Git update the hook compares the last installed commit with HEAD over
`install.sh VERSION hooks migration mods/orbit`. Changes to `install.sh`, `hooks/`, `migration/`
or the updater require review before a manual install. Otherwise the hook lists the changed files
and repeats the install. `ORBIT_NO_AUTO_UPDATE=1` skips one update. `--no-hooks` / `--uninstall`
remove the state and, when no other checkout of the repository still has one, put back the original
hooks (a wrapper that is not a version of `hooks/auto-update` is left in place).

### Maintenance and first use

From the installation clone, `./install.sh --upgrade` fetches the configured upstream and
runs the guide against that revision. The same guide can run directly from Git before the
first pull. It binds the plan to the clone, home, explicit local session and upstream commit.
Only a positive answer starts preparation. Once a transaction exists, retry and rollback use
the saved private helper.

The preparation helper verifies the manifest revision and records an independent recovery
generation before advancing a linked checkout. The installer refuses mixed layouts. The
`--migrate --session NAME` operation pins the local core identity and requires a closed window,
a drained terminal inventory and no active claims. It journals the directory move, settings,
versioned pane edits, drafts, payloads, account links, Git hooks and finally the manifest.
A pending event retains its identity in the private queue.

The mod checks the project before enabling layout, restart and delivery. The CLI and watcher
use the same installed `migration/runtime.py`. Each migrated root has a binding in the private
generation and a separate journal in the common Git directory or non-Git root. The home lock
precedes the project directory lock. An exclusive installer or active maintenance blocks first
use immediately. Commands wait up to three seconds for the project lock and recheck the binding
and metadata after acquisition. A busy root is deferred independently.

On first creation after an upgrade, check tracked metadata and legacy refs and register an
empty journal for rollback. Record existing `orbit/*` branches so rollback leaves them in
place. Ordinary access in a standard checkout checks the binding and journal without running
a Git migration preflight. A pending migration or rollback still requires full discovery.
The project adapter uses Git worktree moves, branch renames and exact record edits. On downgrade
it inventories current work again and retains subsequent edits. Unexpected ownership or changed
publication fingerprints require reconciliation. A subsequent copy update takes priority for
payload rollback. The original source checkout is never reset.

## Updates with `orbit-update`

`install.sh` records `"source": "/absolute/path/to/clone"` in `data/orbit/install.json`. Older installs
need one reinstall to record the path. Commands print one JSON object on success and exit 0.

- `check [--max-age SECONDS] [--json]` compares the installed version with the highest numeric `vX.Y.Z`
  tag on origin. It returns and atomically caches
  `{"checked_at":1797497030,"current":"0.1.1","latest":"0.1.3","available":true,"source":"/abs/clone","error":null}`
  in `data/orbit/update.json`. A result for the same source and version is reused for 86400 seconds
  by default. Use `--max-age 0` to refresh. Missing source, invalid clone or failed lookup still exit 0
  with `available: false`, `latest: null` and an error string. Git runs without prompts with a 15 s timeout.
- `changelog` returns `{current, latest, releases: [{version, date, entries, installed, new}]}`, newest first.
  Entries are bullet text from the clone's `CHANGELOG.md`. When the cache shows a newer release, a quiet
  fetch of origin main and tags adds missing sections from `origin/main:CHANGELOG.md` if possible.
  Without a known latest tag, `latest` defaults to `current`. Only the current release has `installed: true`.
  Each later version has `new: true`.
- The Update button defers for pending UI sends across spaces. In link mode `apply` checks
  local `hc` terminals, lead markers and dev roles, queued notifications and active event claims
  before pulling. A busy or uncertain result exits 1 with a retry message. No automatic retry.
  This is a point-in-time check. An older updater, a manual pull and Git post-hooks cannot
  protect the linked checkout before Git writes it. Keep those operations for idle periods.
- `apply` requires a branch with no tracked edits. It runs `git pull --ff-only` with Orbit auto-update
  suppressed for that pull, then `./install.sh` with `--link` for link mode and `--no-bin` when `options.bin`
  is false, preserving the hook choice. The Update click authorizes installer and hook changes.
  On success it refreshes the cache and returns
  `{"from":"0.1.1","to":"0.1.3","installer_changed":true,"restart_lead":true}`.
  `installer_changed` covers `install.sh` and `hooks/` since the recorded install commit (pre-pull HEAD
  if absent). A refusal or failure exits 1 with a message on stderr.

## Commands built from an engine + settings

`orbit-dev engines` lists the single engine for the calling project. With `--json` it returns an
array with one object like this.

```json
{
  "key": "pi-bolt", "name": "Pi-Bolt", "installed": true, "allowed": true, "default": true,
  "support": "full", "command": ["pi-bolt"],
  "settings": { "model": "", "effort": "" }
}
```

`settings` gives the resolved defaults for each role, with empty strings when unset. `command` is the
resolved base argv, shell-quoted as a string in `settings.command`. Both redact environment values
and sensitive options as in a dry run. `installed` reflects whether the resolved executable is
available. Any other `--engine` key is refused with exit 2.

Use `--engine pi-bolt` with `start` or `run`. A `start --dry-run` without `--cwd` previews the current
directory. Every launch uses the Pi-Bolt flags below.

`--tier low|mid|high` (or the model setting `auto`) auto-routes the model: among enabled models in
that cost tier, pick the one with the fewest active devs, then the least-loaded provider, then the
least recently used (launch timestamps in `$XDG_CACHE_HOME/orbit/dev-model-usage.json`), breaking
ties by id. Tiers use blended cost (input+output)/2 per 1M tokens: `low` ≤ 1.5, `mid` ≤ 6, `high`
above; the default tier is `mid`. An explicit `--model` always wins. A reused slug keeps its recorded
`orbit.model` instead of re-routing.

| Engine | always | model | effort | fresh / resume |
|---|---|---|---|---|
| `pi-bolt` | `--herdr-pi` | `--model <id>` | `--thinking <level>` | `--session-id <uuid>` / `--session <uuid>` |

Base commands: `$ORBIT_PI_BOLT` overrides the configured one. A flag already in the base command
is never added twice; a model, thinking, session or append-system-prompt flag there is replaced.
The mod splits base commands into shell words without evaluating shell code. It rejects
`env --chdir` and `env --split-string` because they can change the working directory or the command
after validation.

All lead launches use Bash and stop if changing to the selected folder fails. Start lead shows the
engine, model and effort. Start and restart send only a Bash invocation with a private, single-use
script path to the interactive shell, keeping environment values out of the input and shell history.

Every lead launch passes `lead-prompt.md` through `--append-system-prompt` on fresh start and resume.
The prompt is minimal: it tells the lead to read `LEAD.md`, run `orbit-dev lead-sync --ack`, then
run `orbit-dev context` and read the handoff before work. `LEAD.md` stays on disk; the prompt is
never concatenated with it.

The mod uses tools in `$HERDR_APP_HOME/mods/orbit/bin` via `python3` or `bash` and reports missing tools
in the bar. The lead inherits this directory first on `PATH` and the app's non-default `HERDR_APP_HOME`.
If the lead's tools lack execute permission, temporary launchers invoke them through their interpreters.
The mod looks for the lead prompt and `LEAD.md` under `mods/orbit/lead` first and uses the legacy
`data/orbit/lead` copy when missing.

## Lead playbook and `orbit-dev lead-sync [--ack] [--json]`

`$HERDR_APP_HOME/data/orbit/leads.json` maps local terminal addresses to lead sessions. Writers lock
the data directory and replace the file atomically with mode 0600. A typical entry looks like this.

```json
{
  "t7": {
    "project": "/abs/root", "engine": "pi-bolt", "playbook": "<sha256>", "version": "0.1.25",
    "started_at": 1797497030000, "acked_at": null, "notified": null, "notified_at": null
  }
}
```

- Times are epoch milliseconds. Start and restart stamp the SHA-256 of the installed `LEAD.md` bytes
  (mod first, legacy copy second). The installed version is for display only. An owned running
  lead discovered without a record starts with null playbook and version. A resumed conversation keeps
  its previous playbook, version and acknowledgement in `resumed_from`, unknown if absent,
  until acknowledgement. A failed resume falls back to a fresh launch. On exit the launcher sets
  `ended_at` so the shell is silent while the prior reading remains available for a restart.
- For a wrapper launch with a checkable argument, `wrapper` records the argument kind and
  launcher name (including a simple mise task name), and `launcher_pid` identifies the Bash process
  that registered the launch. A fresh fallback replaces the resume check.
- From the registered `HC_TERMINAL_ID`, `lead-sync` reports the effective reading and installation.
  JSON includes `terminal`, `known`, `current`, `playbook`, `version`, `current_playbook`, `current_version`,
  effective `acked_at` and absolute `path`. Exit 0 means current, 1 outdated or unreadable and 2 unknown lead. After reading
  in full, `--ack` records the current hash, version and `acked_at`. An unknown terminal cannot register itself.
- Both CLIs warn an outdated lead once per invocation on stderr. When the text changes under
  the same version, the warning and bar show the version once with “changed since”.
  The optional `installed` cache in each entry lets them check file identities and reuse the hash
  and, for copies, the display version with one registry read. Links recheck the checkout's version.
  A changed file triggers a fresh lookup. Unregistered terminals receive no warning.
- **Lead outdated** means the effective hash is unknown or differs from the installed playbook.
  A matching launch stamp alone does not confirm reading. With no acknowledgement, the bar shows
  **Lead hasn't read the playbook** after the first observed turn ends or runs for two minutes.
  An idle session awaiting its first request gets no reminder. A current acknowledgement clears either badge.
- For either badge the mod sends one reminder per installed hash to its verified idle lead, independently of Wake on events.
  It shares the event turn guard. A successful send records `notified` (hash) and `notified_at`.
  **Tell it to re-read** requests another reminder when idle. **Restart lead** uses the normal guarded restart.
  A reminder grants no authorization.

## Shared lead context

Use the same main checkout as `orbit-ticket`. Outside Git use the current folder.
`orbit-dev context [--engine pi-bolt] [--json]` only reads local files. The engine is the explicit
key, the active terminal's registered lead, the project's lead, `roles.lead`, then `pi-bolt`.
This selection also stamps `state`. It doesn't change which engines can launch.

Text headings and JSON fields follow this order. Each file has an absolute `path`, `text` (up to
8192 bytes of UTF-8), `truncated` and an optional `error`. Missing optional files are skipped.

1. `state` — `.orbit/lead-state.md` (Orbit orchestration handoff).
2. `pi_memory` — read-only `<root>/.pi/LEDGER.md` (optional team ledger) followed by up to 12 active
   durable project memory entries in `$PI_SAWTOOTH_MEMORY_DIR/memories/<slug>/*.md` (default
   `$PI_CODING_AGENT_DIR/memory/memories/<slug>/*.md`, matched by Git root-commit SHA-8 suffix or
   non-Git path FNV-1a hash). Entries with `type: session` are skipped; revisions sharing the same
   `type`, `scope` and `slot` (or normalized `title` when no slot is set) collapse to the newest
   file. `memory` holds any legacy `.orbit/memory.md` left from an upgraded checkout.
3. `instructions` — `$PI_CODING_AGENT_DIR/AGENTS.md`, the root's `AGENTS.md`, then the root's
   `CLAUDE.md`. In `data/orbit/config.json`, `"shared_instructions": ["~/rules.md", "docs/preferences.md"]`
   replaces this entire step. Paths may be absolute or relative to the main checkout.
   An empty list disables this step. Read at most 12 paths and flag `instructions_truncated` for more.
4. `reminder` — use `pi-sawtooth` (`read_ref({id:"ledger"|"handoff"})` and `compact_context({ledger:[...]})`) for durable memory, and read `.orbit/learned.md` with `orbit-ticket learned`.

`orbit-dev state --file F [--engine KEY]` replaces the orchestration handoff with a UTC `updated_at` and
`engine` header and the supplied text (capped at 8192 bytes including metadata). `state --show` prints it.
Durable project facts and preferences live in `pi-sawtooth` rather than a separate `orbit-dev memory` CLI.
Writes to `lead-state.md` lock `.orbit/` and replace regular files atomically with mode 0600, as for `learned.md`.
Keep `.orbit/lead-state.md` out of Git. If needed, create a local self-ignoring `.orbit/.gitignore`.
Never edit existing ignore rules or write to a tracked or still visible path.

Dev worktrees never write the canonical Pi-Bolt memory directly. `orbit-dev` prepares an isolated
overlay under `<appHome>/data/orbit/dev-sawtooth/<fnv1a8(main-checkout)>-<fnv1a8(worktree)>/{memory,records}`,
sets `PI_SAWTOOTH_MEMORY_DIR` and `PI_SAWTOOTH_PROJECT_DIR` to the overlay, sets
`PI_SAWTOOTH_BASE_MEMORY_DIR` to the canonical `$PI_CODING_AGENT_DIR/memory` store for live read-only
layered access to durable non-session facts (preserving Dev overlay writes across restarts without
purging), and sets `PI_SAWTOOTH_DISABLE_BG_SYNC=1`. An explicit `PI_SAWTOOTH_MEMORY_DIR`,
`PI_SAWTOOTH_BASE_MEMORY_DIR`, or `PI_SAWTOOTH_MEMORY_DISABLE=1` is preserved. On merge,
`orbit-dev promote-memory <slug> [--cwd PATH] [--dry-run] [--json]` promotes active durable
non-session facts (excluding `type: session` handoffs) from the Dev overlay into the canonical store.

## CLI help

`orbit-dev integration [--json]` reads the main checkout's current level on each call, including from
a linked worktree. It prints `ask`, `merge` or `push` and exits 0. With `--json` it prints
`{"integration": "merge", "source": "project"}`. Source is `project` when the project sets the key (even
to an invalid value), otherwise `default`.

`orbit-dev decisions [--json]` reads the same project's current settings without writing.
Text prints the two group headings above and one line per key in order, e.g. `product  on`
or `money  off`. JSON returns `{"decisions": {…}, "all": false, "source": "project"}` with
every known key resolved to a boolean. `all` is true only when every key is on. Source is
`project` when `lead.decisions` is present, otherwise `default`, even for the `auto` fallback.

`orbit-dev`, `orbit-ticket`, `orbit-status`, `orbit-open`, `orbit-restart-lead` and
`orbit-rsi` accept `-h` and `--help` before reading settings or stdin or contacting Herdr.
Help exits 0 and invalid options exit 2. JSON output guarantees apply to valid data requests.

## Recursive Self-Improvement (RSI): `orbit-rsi`

`orbit-rsi` (`mods/orbit/bin/orbit-rsi`, package `mods/orbit/rsi/`) supervises
project optimization loops. `--root` resolves to the given folder's Git toplevel, else the folder,
else the current directory. Subcommands: `init`, `lint`, `preflight`, `run`, `status`, `report`,
`dashboard`, `stop`, `kill`, `promote <run-id> <elite-id> [--branch]` and
`harness list|rollback [version]`. Exit 0 on success; 2 on usage, config, lint, preflight or
missing-run errors; `run` returns 0 only when the final status is `done`, else 1. `--json` prints
machine-readable output on `init`, `lint`, `preflight`, `run`, `status`, `report`, `dashboard` and
`harness`.

`run [--root DIR] [--budget USD] [--hours H] [--iters N] [--headless] [--skip-models] [--bg]
[--json]` overrides `budget.max_cost_usd`, `budget.max_wall_minutes`, `budget.max_iterations` and
forces headless workers with `--headless`. `--bg` spawns
`hc run --bg --no-parent --no-notify --json --cwd <root> --label orbit.role=rsi-daemon --label
orbit.root=<root>` and returns the daemon address. `stop` writes `<run-dir>/stop.flag`; `kill`
also sends SIGTERM to the pid in `state.json`. `promote` force-creates or updates the target branch
(default `project.output_branch`, else `rsi/<run-id>/<elite-id>`) at the elite commit without
touching HEAD. `dashboard [--root DIR] [--run RUN_ID] [--json]` is read-only and returns
`configured: false` with exit 0 when no config exists; otherwise it includes project settings,
`harnesses`, and `latest_run` (`state`, `archive`, `bandit`, `lockbox`, the last 30
`results.tsv` lines and the truncated `morning_report`).

### Config: `rsi.toml` or `rsi.json` (version 1)

`load_config` prefers `rsi.toml`, then `rsi.json`. Parsing TOML requires Python 3.11+; JSON works on
Python 3.9+. `version` must be 1. Sections and defaults:

| Section | Keys (default) |
|---|---|
| `project` | `name` (folder name), `base_branch` (`main`), `output_branch` (`rsi/overnight`), `mutable_paths` (`[]`), `immutable_paths` (`[]`), `max_diff_lines` (800), `max_files_changed` (12), `goal` (`""`) |
| `budget` | `max_cost_usd` (10), `max_wall_minutes` (360), `max_iterations` (80), `max_iter_minutes` (15), `max_iter_cost_usd` (0.75), `max_consecutive_fails` (8), `concurrency` (1) |
| `worker` | `mode` (`herdr` or `headless`, default `herdr`), `pi_command` (`pi-bolt`), `exclude_tools` (`["ask_user_question"]`), `offline` (false), `extra_args` (`[]`) |
| `models` | `explore` (`[]`), `exploit` (`[]`), `meta` (`[]`), `efforts` (role defaults `explore=medium`, `exploit=high`, `meta=high`), `bandit` (`ucb1`, `thompson` or `fixed`), `explore_ratio` (0.35) |
| `search` | `mode` (`evolve` or `elite`), `archive` (`scalar`, `pareto` or `map-elites`), `higher_is_better` (true), `parent_selection` (`best`, `ucb` or `diverse`), `elite_branch_factor` (3), `novelty` (`reject_duplicate_diff` true, `reject_dead_end_similarity` 0.90, `max_signature_correlation` 0.85), `map_elites.axes` (required for `map-elites`) |
| `referee` | `command` (`[]`), `timeout_sec` (300), `lockbox_command` (`[]`), `oracle_patch` (`""`) |
| `outer_loop` | `enabled` (true), `cadence_iters` (10), `stagnation_iters` (6), `max_meta_cost_share` (0.15, max 0.5), `surfaces` (`strategy_notes`, `project_probes`, `pi_shadow_extension`, `routing_weights`), `max_strategy_lines` (120), `probation_iters` (6), `ab_trials` (2), `require_prediction` (true), `rollback_on_regression` (true), `forgetting_canary_command` (`[]`) |

`rsi.toml`, `rsi.json`, `referee/**` and `.git/**` are always immutable in addition to
`project.immutable_paths`. Candidate diffs are validated before evaluation: non-empty, only under
`mutable_paths` (when set), never under `immutable_paths`, no symlinks or path traversal, within
`max_diff_lines` and `max_files_changed`.

### Referee protocol and host pin

`referee.command` (and `lockbox_command`) runs in a temporary directory containing a `git archive`
snapshot of `base_commit` without `.git` (base copy and patched candidate copy). The working
directory is the candidate copy; environment adds `RSI_CANDIDATE_DIR`, `RSI_BASE_DIR`, `RSI_RUN_ID`,
`RSI_ITER`, `RSI_PARENT_ID`, `RSI_MODE` (`eval`, `lockbox` or `oracle`) and, when archive
signatures exist, `RSI_ARCHIVE_SIGNATURES` (path to a JSON list). The command must exit 0 and print
one JSON object: `ok` (bool), `gates` (object), `primary` (number), `metrics` (object),
`descriptors` (object), `signature` (list of numbers) and `diagnostics` (string). Timeouts and
non-zero exits retry up to once for `eval`/`oracle` and never for `lockbox`; repeated failure
produces an infeasible verdict with `infra_error`. Before every evaluation the SHA-256 manifest of
`rsi.toml`/`rsi.json` and `referee/**` in `pinned/` must verify. `preflight` runs `lint_config`,
pins the referee into `preflight-pin/`, verifies it, runs a tamper self-test that must reject a
`referee/grade.py` edit, evaluates the no-op baseline, and optionally runs `oracle_patch` with
`RSI_MODE=oracle`.

### Run directory, archive and outer loop

Host data lives in `<appHome>/data/orbit/rsi/<slug>-<sha256(root)[:12]>/`:

- `runs/<run-id>/` — `state.json`, `results.tsv` (`iter`, `parent`, `model`, `effort`, `cost_usd`,
  `primary`, `status`, `detail`), `events.jsonl`, `archive.json`, `bandit.json`,
  `dead_ends.jsonl`, `lockbox.json`, `morning_report.md`, `stop.flag`, `prompts/`, `sessions/`,
  `worktrees/`, `pinned/` and `sawtooth/<session-id>/{memory,records}`. `run-id` is
  `YYYY-MM-DDTHH-MM-SSZ_<hex6>`.
- `latest.json` — `run_id`, `run_dir`, `status` and `updated_at` for the newest run.
- `harnesses/` — `v000` base plus candidate and promoted versions and an `active` symlink.
  Allowed entries are `strategy.md`, `probes/`, `extensions/`, `routing_overrides.json` and
  `manifest.json`; forbidden patterns (references to `referee/`, `rsi.toml`/`rsi.json`, `lockbox`
  or `RSI_LOCKBOX`) are rejected. Candidate harnesses go through A/B trials; promotion rejects
  lockbox overfitting; `rollback` repoints `active` to the previous version.

Each worker trial runs in a fresh worktree under `runs/<run-id>/worktrees/` and gets its own
`pi-sawtooth` overlay at `runs/<run-id>/sawtooth/<session-id>/{memory,records}`, seeded only with
active non-session `MUST` rules and with `PI_SAWTOOTH_DISABLE_BG_SYNC=1`. `herdr` workers run via
`hc run --bg ... --label orbit.role=rsi`; `headless` workers run Pi-Bolt directly. Per-iteration
cost, `max_iter_minutes`, `max_consecutive_fails`, `max_wall_minutes` and `stop.flag` breakers stop
a trial or run. At run end, up to three elites (including `base`) are evaluated once with
`lockbox_command` when configured, and the morning report lists elites and the promote command.

### RSI workbench tab

`rsi.js` adds the **RSI** nav tab (`orbit-rsi`, sparkle icon, tooltip "Open Orbit RSI
workbench · overnight self-improvement loops") to the bar and opens a `Orbit RSI` Herdr tab via
`tab.new {space, mod: "orbit", name: "Orbit RSI", props: {space, folder, part: "rsi"}}`. One
RSI tab exists per space; opening it again selects the existing tab. The pane polls
`orbit-rsi dashboard --root <folder> --json` every 2.5 s and shows the unconfigured empty state
with **Initialize rsi.toml**, or the header, **Preflight**, **Start overnight run**, **Stop
gracefully** / **Kill now**, Archive Elites with **Promote** and Lockbox badges, Model Bandit ROI,
Outer-Loop Harnesses with **Rollback**, and the last 15 iterations.

## Project GitHub issues: `orbit-github`

Use `ISSUES.md` alongside `LEAD.md` for the lead's procedure. The command uses the signed-in
GitHub CLI (`gh`). Default to the current directory's repository from `gh repo view`.
An issue URL selects its own repository.

```text
orbit-github list  [--all] [--json] [--repo OWNER/NAME]
orbit-github show  <number|issue-url> [--json] [--repo OWNER/NAME]
orbit-github reply <number|issue-url> --stage ack|question|answer|fixed --file BODY.md
                      [--commit SHA] [--close completed|not-planned] [--force] [--dry-run] [--repo OWNER/NAME]
orbit-github skip  <number|issue-url> [--repo OWNER/NAME]
```

`list` paginates all open issues and those closed in the last 30 days, excluding PRs.
Text shows one line per issue. JSON returns `repo` and an `issues` array. Each issue has
`number`, `url`, `title`, `author`, `state`, `status`, `reason`, `last_activity`, `labels` and
`tickets` (each with `id` and `status`). A ticket links to an issue by URL in its detail
or a comment. `show --json` returns one issue with its `body` and `comments`.

`reply` joins three parts with blank lines. It adds an AI disclosure naming Orbit and the
current GitHub login before the body and `<!-- orbit:issue-reply stage=<stage> -->` after it.
Supply only the body in the file.
Only markers from the current login or an OWNER, MEMBER or COLLABORATOR count. Fresh activity
means a comment without a trusted marker or an issue body edit by a non-maintainer, non-bot
after the last trusted marker or local skip. `skip` records the latest activity in
`<main checkout>/.orbit/github.json` locally. Never commit it.

Each issue has one status. Only the first three appear without `--all`.

| Status | Condition |
|---|---|
| `followup` | Fresh activity since a reply or skip. |
| `announce` | Open or closed, at least one linked ticket remains after excluding canceled tickets and all are done with no later `fixed` or `answer` marker. Also covers issues opened by a non-maintainer and closed as completed within 30 days without a maintainer comment. |
| `new` | Open, no marker or skip, and no non-bot comment or the latest one is from a non-maintainer. |
| `skipped` | Skipped with no fresh activity. |
| `waiting` | Everything else. |

`reply` checks fresh data under a local lock. Without fresh activity after a trusted marker,
allow only `ack` or `question` to advance to `answer` or `fixed`, and `answer` to `fixed`.
Only an explicit user request permits `--force` to override this guard. `fixed` requires
`--commit SHA` reachable from the default branch on GitHub. Append a commit link if the
body omits the short SHA. Only `answer` and `fixed` accept `--close`. `--dry-run` checks the
same guards and prints the exact comment and actions without making changes.

After posting, add `🤖 Orbit (AI)` (create with color `8250df` if missing). For `question`,
also apply the existing `question` label if available. Missing label rights produce a warning.
Report a failed close separately so the comment is never reposted. Exit 0 on success,
1 on error (including invalid input or missing GitHub access), 4 on guard refusal with no post.

## Auto issue

Settings saves consent in `data/orbit/auto-issue.json` under `projects[<main checkout>]`.
Only literal `enabled: true` with a fresh, random `generation` allows reporting for that project.
Worktrees share their main checkout's choice. Outside Git the folder is the project.
Missing or unresolved projects and legacy top-level consent are off. Check before collecting
command crashes, mod faults or lead reports. Saving off revokes that project's generation
and clears just its unsent reports. The top-level GitHub access `status` is shared.
Access checks on Settings open, every 15 minutes while running and before delivery
update the status independently. A missing CLI, expired login, missing permissions or disabled
issues pause delivery. Network errors are temporary. Resume without changing consent.

`orbit-issue report --component NAME --summary TEXT --expected TEXT --actual TEXT` accepts
a known component (see `--help`) and three generic single lines of at most 240 characters each.
Off is a no-op. Refuse unsafe text or unreadable project context with exit 2. Report the rule
locally without echoing the input. Match private names at word boundaries, ignoring case and
internal separators. Exempt the project names `orbit` and `herdr-orbit` and the default
branch names `main`, `master`, `trunk`, `develop` and `dev`.

Crash hooks supply only fixed identifiers and Orbit frames. No diagnostic strings,
argument values or project data enter a crash report. The mod supplies a fixed site and
exception kind.

A detached worker uses the existing github.com login through noninteractive `gh`. It searches
open and closed issues by versioned fingerprint before posting to `kanniep/herdr-orbit`.
Search failures never authorize a post. The private, atomic 0600 `issue-queue.json` holds at
most 20 pending reports plus sent fingerprints and the rolling 24-hour limit of three posts
across the installation. Each pending entry pairs the report with a local hash of the main
checkout path and its consent generation. Discard unbound or revoked entries and recheck
consent immediately before posting. Only the report contributes to the fingerprint and public content.
A worker lock serializes submissions. A separate lock protects local changes during network I/O.



## Dev terminal (written by `orbit-dev`, read by the mod)

`orbit-dev start` and `run` pass the new dev's resolved `--cwd` to Pi-Bolt. Command previews
redact environment assignments and sensitive options. Wrapper warnings identify only the program and
failed hc commands report only the operation and a sanitized reason.

A dev runs in a herdr-core terminal **without a pane** named `dr-<slug>` (≤ 32 characters).
Use the exact slug for tickets and devs. It must contain 1–29 lowercase ASCII letters, digits,
underscores or hyphens, with no leading or trailing hyphen. A raw `dr-x` slug maps to `dr-dr-x`.
Reject aliases instead of normalizing or truncating them.

| Label | Value |
|---|---|
| `orbit.role` | `dev` |
| `orbit.engine` | `pi-bolt` |
| `orbit.task` | `--task`, else the first Markdown heading (`#` through `######`) for `run`, else the slug. Separate `start` needs `--task` for a title |
| `orbit.slug` | exact dev slug |
| `orbit.number` | positive decimal integer N, displayed as Dev #N within the project |
| `orbit.launch` | SHA-256 of the resolved working directory and effective engine command |
| `orbit.instance` | unique random value per launch |
| `orbit.lead` | the lead's hc terminal id (`$HC_TERMINAL_ID`), may be absent |
| `orbit.project` | the repository's main checkout (also for a worktree) |
| `orbit.model` | the resolved model id (explicit or auto-routed), omitted when no model is set |

Use the terminal name only for discovery. Verify the dev role, project, full slug and presence of a task title.
Resolve the project from `--cwd` for launch and from the calling directory for standalone commands. Refuse
collisions and incomplete identity labels, including old devs without a slug. Address subsequent reads, input,
kill and removal by the verified hc address. Check the instance on subsequent lookups. Reuse requires the same
engine, working directory and launch settings. An auto-routed launch reuses the slug's recorded model.

- `start` and `run` reserve the lowest positive number unused by another live dev in the same
  `orbit.project`. Prefer the same slug's previous number if free, first from its terminal, then
  from its open tickets. Stopping a dev frees its number. Launches share an exclusive lock on
  `.orbit/dev-number.lock` in the main checkout through publication of the label. A dry run
  previews `orbit.number=1` without contacting hc or reserving a number.
- `orbit-dev ls` lists live devs of this project (`--all` includes other projects). Each row has
  tab-separated terminal name, address, state, engine, task, cwd and number (`Dev #N`, or `-`
  for an older terminal without a number).
- `ask` accepts only idle or done devs. A busy or starting dev receives no input and keeps its report.
  `hc send` submits a single line pointing to the brief with Enter. A timed-out send to an
  idle dev is repeated (3 attempts, under 30 s) only while it stays idle on the same turn without the text on
  its last screen lines; a reaction counts as delivery, anything else exits 1. Herdr reports state via OSC 7501.
  Without a status the terminal stays starting, startup times out after 90 seconds and
  `wait` exits 2 at `--timeout` (default 3600 seconds). After a send, an idle or done report can finish
  the wait after 60 seconds even if the turn counter never advances. Silence alone cannot confirm completion.
  Basic status includes the engine key, `engine_name` and state.
- `run` exits 2 on readiness or turn timeout, 3 on a block or engine error and 4 if the dev disappears,
  including at startup. Bad input and missing reports exit 1 except for the paused ticket case below.
  Automatic stop after success requires a dev created by this invocation that remains idle or done, no
  active pause and no `--keep`. Reused devs stay open.
- `start`, `run`, `ask` and `reply` refuse dispatch with exit 2 if any open ticket for that exact
  slug belongs to `lead` or `user`. Name the ticket and assignee. Away restrictions still apply.
  Launch or reuse and successful input clear lead activity. Sending a turn with `ask` (including
  `run`) or `reply` also returns `review` to `doing` when `waiting_on` is empty.
- `run`, `ask`, `reply` and `wait` move `doing` to `review` on a completed turn (0), a missing
  expected report (1, lead comment `Dev turn ended without a report`) or disappearance
  (4, `Dev exited: <reason>`). Timeout (2), a blocked or errored dev (3), pause (5), bad input
  and failed delivery leave status alone. Explicit `stop` moves `doing` to `review` with
  `Dev stopped`. Automatic writes require the exact slug, dev assignment, unpaused state,
  expected status and unchanged ticket revision. Ticket write errors preserve the turn exit code.
- Keep the input, `--log` and `--expect` paths distinct. Outputs must be regular files without symlinks
  in their paths or extra hard links. Replace logs atomically from a private file after a successful,
  nonempty history read, which may take up to 30 s. During `ask`, `run`, `reply` and `wait`, a log that
  cannot be saved is left unchanged with a warning and the turn keeps its exit code. `stop --log`
  fails instead and keeps the dev. Stage an existing report beside the original before sending. Restore it on
  failed delivery unless a concurrent writer has taken the path. On a failed turn, keep the previous
  report under the reported `.orbit-previous-*` name so `wait` cannot accept stale output.

### Per-dev inbox

Each task has a private `<appHome>/data/orbit/inboxes/<key>/<slug>.json`. Use the events
key (SHA-256 of the UTF-8 main checkout path) and the full ticket slug (`[a-z0-9_-]+`).
Never import notes from a checkout. Use a fresh slug for a different task. The inbox survives
restarts. Writers flock the project inbox directory across read, change and atomic replace (0600).

```json
{"version":1,"root":"/abs/root","slug":"auth","notes":[
  {"id":1,"text":"Test expired sessions","state":"pending","at":1797497030000,
   "attempts":1,"reminded":true}
],"last_send":{"instance":"f29c","turn":3,"at":1797497035000}}
```

- `orbit-dev note SLUG TEXT` or `note SLUG --file F` appends 1–4000 trimmed characters.
  IDs start at 1 in each inbox, in order, never removed. Times are Unix milliseconds.
  `inbox SLUG [--json]` lists all notes in order (JSON array), without acknowledging them.
  `inbox --mine` uses the current `orbit/<slug>` branch and marks pending notes read.
  `inbox --mine --done N` completes a read note without acknowledging any others.
  `note SLUG --cancel N` cancels a pending or read note. Done and cancelled are final.
  A single change returns the note. Repeating the same transition is harmless.
- Dev cards show pending and read counts. Opening the list leaves the states intact.
  The dialog can append, mark read (`inbox SLUG --read N`), mark done (`--done N`) or cancel.
  The mod supplies `--root ROOT --data DIR` and resolves the private folder with `inbox --path`.
- With the tab open, independently of lead wakes, observe a live local dev idle for
  1.5 s on the same turn and launch. `inbox SLUG --deliver JSON` takes the observed
  `{address,instance,created_ms,turn,pid}`, checks tickets and verifies identity and readiness
  again with hc. Only delivery needs the active `--mandate M-3` and dispatch checks below.
  Leave reminders pending during the dispatch hold. Notes can still be queued and read.
  Skip notes predating this launch, pauses, blocked, parked, waiting or closed work.
  A successful `run` keeps a dev with outstanding notes open. The feed launcher adds its own
  bin directory to PATH and forwards a non-default HERDR_APP_HOME so the dev sees the same inbox.
- Send one fixed, unforced message pointing to `inbox --mine` for the pending batch. Never
  paste note text. Use `hc send --if idle` so a new turn during delivery prevents input.
  A `done` status waits for `idle` because hc cannot condition a send on `done`.
  Only reading acknowledges it. Reserve before sending (`reminded` defaults
  false, `attempts` defaults 0), allowing another batch on a new turn or after 30 seconds.
  Retry definite failures up to three attempts. A timeout or crash after reservation can lose
  the reminder. Keep the notes pending for milestone pickup without risking a duplicate send.

## Orbit tabs and panes

The **Orbit Board** tab (`part: "board"`) and **Orbit RSI** tab (`part: "rsi"`) are separate
Herdr tabs in the same space. `tab.new` passes `{space, folder, part: "board"}` or
`{space, folder, part: "rsi"}`; each tab has one pane named `Orbit Board` or `Orbit RSI`.
The bar opens or selects the tab (`orbit-board` / `orbit-rsi` nav tabs); closing either tab
leaves the Orbit layout intact. The RSI workbench polls `orbit-rsi dashboard --root <folder>
--json` every 2.5 s.

### Optional Orbit layout

The window-wide option is off without `data/orbit/layout.json`. Settings invokes `mods/orbit/layout.py`
with the window’s app home. Confirmation names the active layout. Orbit checks that name again,
requires Herdr 0.1.21 and checks hashes for shipped renderers and the stock main layout. Personal
renderers must contain each required anchor exactly once. An incompatible tab renderer blocks activation.
An incompatible pane header stays in place and Settings shows **Tabs only**.

Herdr clones the compatible mods and the active layout under fresh names. Orbit changes picture
lookups in the cloned mods and only their references in the layout copy. Herdr selects the copy,
duplicates clicks and adds a temporary entry for any saved options in `settings.json`. Herdr owns
`layouts/.state/`. Orbit never writes there. The private record stores the original layout, settings
snapshot and source and copy fingerprints. Turn off and uninstall restore the prior choice if the copy
is still selected, preserve unrelated settings changes and leave edited copies alone. If the original
disappears, Settings offers an explicit return to main. Changes to the original layout, its renderers
or saved options mark the copy stale. Refresh clones the original again, keeping the previous copy
until the replacement passes verification.

`layout.js` registers local bar and Board owners in memory using exact space, tab, pane and mod props
from the core’s `herdr-app` document. Closing the owner unregisters it. The renderer rechecks live panes,
terminal addresses, creation times and pinned markers. It never uses displayed titles or changes program
definitions. Where the cloned renderer has the standard icon lookups, it draws the D in the
current accent on graphite. Older copies pick this up on confirmed Refresh. A missing owner
falls back to the original engine picture for terminals and tabs.

### Local ownership

Orbit runs in local spaces only. The launcher and restored copies reject remote spaces before opening
project files or starting processes. Only local terminals can join a project. The launcher captures its
space, tab and sole unnamed Orbit pane on creation. Only initial focus can break a tie between
candidates. The launcher leaves the tab open if the choice remains ambiguous, the identity changes
or the tab gains another pane. While it is open, its pane is never a main copy's bar: Herdr can run the
new main copy's init before it lists the new tab, when the launcher's pane is the space's only Orbit pane.
A main copy also forgets a bar whose pane has gone and looks for its own again.

The launcher passes the space folder as `props.folder` to the main copy. In a Git project,
successful lead-side ticket writes (`add`, `set`, `done`) and dev launches or reuse (`start`, `run`)
best-effort label `$HC_TERMINAL_ID` with `orbit.project=<main checkout>`. Reads, view actions,
automatic review updates and dry runs do not select a project. A failed label never fails the command.
Both CLIs require a `orbit.marker` starting with `orbit-lead-` and always skip terminals with `orbit.role=dev`.
Only the verified local lead's latest label selects the project for the bar, headers, devs, Files,
Tickets, notifications and newly opened Settings. An open Settings dialog stays bound to its
original project. Files waits for an open ticket edit to finish before changing boards.
A queued restart cannot transfer to another project.

Each lead and feed split gets a unique marker as Bash's `$0`. The main copy saves the marker and the
tab, pane, terminal and creation time in its own `localStorage`. It checks them against the live terminal
before acting. Once that identity is pinned and argv still shows the marker, Orbit also writes the
marker as the terminal's `orbit.marker` core label (`hc label`). A core restart (reboot, `hc server stop`,
crash) relaunches a kept terminal as a plain shell with the same address, creation time and labels, but
its argv loses the marker. The label then stands in for the argv marker, but only for that saved pane,
terminal and creation time. It never claims a new split. A pinned pane with neither marker stays
unverified. When a restarted lead pane holds a bare shell and the folder permits automatic launch,
Orbit starts the lead there once per
relaunched shell PID, recorded as `recovered`, with the same checks as Start lead. A failed start is not
retried. The shell the lead's own launcher leaves when the agent quits still carries the marker and
waits for Start lead. For a slot without a saved identity, it adopts a single matching local terminal in its
own tab. It recognizes the feed by its marker label or exact legacy idle command. A name alone
cannot identify a terminal. The lead must match the guarded Bash script or
the older launcher for Pi-Bolt or the exact configured wrapper. Adopted panes keep the same
identity checks except for the marker. If several panes match a slot, Orbit lists them and pauses
repair and **Layout** until the ambiguity clears. A missing owned pane is rebuilt even if the user
has opened other terminals.

On a visible, complete tab, Orbit upgrades a verified idle feed or stale monitor after setup
and lead restarts finish. New feed commands carry a fingerprint of `activity.py`. Orbit saves
the exact monitor command with the split identity to recognize later launcher changes. The first
monitor had no fingerprint. For that version Orbit reconstructs the command for this tab and root.

Before splitting and again before closing the old feed, Orbit checks its pinned identity and
requires `hc get` to show the same launch and foreground argv, with the terminal PID in front.
It saves the replacement marker before requesting one split inside the old pane. Only a matching
local split that has reported as Orbit or cleared its status (`reported: true`, `status: null`)
can take over. A delayed split can complete after a reload without a second request.
No layout rebuild or terminal input is needed.

The Dev team pane runs `activity.py` on the local `hc events --json` stream. It replaces its in-memory
inventory on each snapshot. It recognizes the lead in its tab by its Bash marker or marker label
and follows its absolute project label. While that lead reports `working`, the feed clears its
own OSC 7501 report (`state=clear`) so Herdr lists the lead only once. Otherwise the feed reports
`working` as `app=orbit` while any of these hold.

- A live local `orbit.role=dev` with the exact current `orbit.project` reports `working`.
- A background record of that lead reports `working`.
- A direct non-dev child of that lead reports `working` or runs a plain command without an agent report.

The feed clears its report when none apply and on stream loss before retrying. The feed writes no agent
input, labels or turn counters. Wake-ups, restart checks and `orbit-dev wait` still read the individual
terminals. Herdr computes the space status in the order blocked, done, working, idle. A completion outside
the user's view can therefore show as done until seen.

Before Start lead or restart sends the private script invocation, the pane must show a shell and
`hc get` must confirm the same live local terminal and creation time with `status: null`. The foreground
PID must match the terminal PID. Since a `bash -c` launcher can have that same PID, `foreground.argv`
must contain only Bash or the configured shell, alone (as a core restart relaunches it) or with its
`-i` flag. If the script directory remains
five seconds after sending, Orbit removes the unused script and shows a notice. It never retries
the send automatically.

**⋯ → Exit** confirms in a dialog bound to the local bar, tab, project and verified lead.
It checks each worktree with read-only Git status and tests whether its HEAD is an ancestor
of the main checkout's HEAD. All worktrees and branches stay in place.

Confirmation suspends repair, restart, polling and queue delivery. Each local live dev with an
exact `orbit.project` label goes through `orbit-dev stop` from that root. The verified lead
gets the same Ctrl+C pair as restart, with up to ten seconds to return to its shell. The mod also
calls `_lead end` for that terminal. Closing the tab ends its watchers and CI polling. Pending
notifications and private events remain for the next lead to recheck. If there are unrelated
panes in the tab, close only Orbit's panes. A failure at one step does not skip later steps.

Only an explicit Exit marks the verified session in `data/orbit/lead-sessions/<space>.json`
with `reopen: true`. For the same folder the replacement pane waits at a shell for **Start lead**.
This permits resume across a changed terminal identity, still requiring the same engine and
folder. A normal status sample for the new session replaces the marked record.
Core restart recovery otherwise requires the pinned terminal, creation time and marker.

The **Tech lead** header defaults to **Terminal**. The main copy remembers **Brief** per project root
in its local storage. It resizes the shared horizontal border down to Herdr’s minimum terminal height.
The lead remains attached to its pane and keeps running. Returning restores the header height and
focuses the verified terminal. No terminal shortcut is bound by the Brief.

While Brief is visible, the main copy reads the space’s saved lead session for the same folder and
terminal identity. The local reader takes up to six messages (480 characters each) from the Pi-Bolt
session JSONL under `($PI_CODING_AGENT_DIR || ~/.pi/agent)/sessions/--<encoded-cwd>--/`. It skips malformed and oversized
records, tool and reasoning blocks, and likely credentials. It reads the handoff from
`.orbit/lead-state.md` and counts numeric check exits in the latest `.orbit/runs/<slug>/report.json`.
Board and Dev team data supply CI, waits, integration evidence and decisions. Closing a ticket does
not prove a merge. The Brief reports source and sync times. It never writes excerpts to shared storage.

Only Enter in the composer or its send button queues text. One message at a time stays in memory
for that project and lead. The same 1.5 s idle/done observation, core identity and turn recheck,
anonymous send and delivery lock used for lead events apply even with Wake on events off.
A change of project or lead cancels pending delivery. Closing or reloading the tab drops the queue.
An unconfirmed send requires checking the terminal before retrying. **Restore** copies the unsent
text into an empty composer without submitting it.

A feed switch can restore keyboard focus only within the call that changed it. Later clicks keep focus.

The Files column maps each dev to a worktree: its terminal cwd (`cwd`, else `foreground.cwd`) under the longest
`git worktree list` path (the main checkout, or `.orbit/worktrees/<slug>`). A dev worktree's stats are measured from
`merge-base(HEAD, <main checkout branch>)` (its commits plus its uncommitted work; "Uncommitted" switches to `HEAD`);
the main checkout's against `HEAD` (the empty tree before the first commit). Untracked files count as all added.
Files treats every path component literally, including `__proto__`. Changed and All draw only visible rows.

The editor checks file size with Python 3 and distinguishes missing files from read errors. It refuses binary
files and files over 1,000,000 bytes. While editing, it keeps a private local draft under
`$HERDR_APP_HOME/data/orbit/drafts/` (mode 0700). Each draft records the absolute path, original disk text
and edited text. Herdr closing the window or reloading the mod leaves the draft available on reopen.
Recovering against a changed disk version requires Reload or explicit Overwrite. A failed save keeps the edits
and shows the error until a successful retry. Saving, undoing all edits or explicitly discarding clears the draft.
Checkpoints during typing and a best-effort final write on close cannot guarantee the last edits after a crash.

## `orbit-ticket`

The CLI and the Tickets view share `.orbit/tickets.json` in the project's main working tree: from a linked
worktree, the main checkout; from a submodule or a separate Git directory, that repository's own working tree
(`core.worktree`); beside a bare repository, its parent folder. Every command accepts `--root DIR` (default
current folder). Outside Git, that folder is the root.

- `add TITLE` prints the new ID. `list` hides backlog, done and canceled tickets. `list --json` includes backlog tickets.
  `--all` includes every status in both formats. `show ID --json` returns one ticket.
  `set ID` updates fields (`--dev none` clears the slug and number). `done ID`
  sets status to `done`. `learned` prints `.orbit/learned.md`, where the view records user reassignments.
- With `--json --with-revision`, `list` and `show` include an opaque `revision` of the stored ticket. Pass it to
  `set ID --if-revision TOKEN --if-status doing --if-dev SLUG --if-assignee dev` for a conditional
  edit. `--if-revision` alone checks only the revision, even on a paused ticket. `--if-status`, `--if-dev`,
  `--if-assignee` and `--if-ready` require an unpaused ticket. `--if-ready` also requires empty `waiting_on`.
  Check all supplied conditions under the writer lock. A mismatch exits 4 without writing.
- `set ID --activity preparing|reviewing|integrating|fixing|none` sets `activity` to
  `{"by":"lead","phase":"reviewing","at":"2026-12-20T12:00:00Z"}` with the selected phase
  and current UTC timestamp, or null for `none`. Missing means null. Activity alone leaves
  history, `updated_at` and notifications intact. Clear it on dev handoff and when entering
  `done`, `canceled` or `blocked`. Text list and show append e.g. `lead:reviewing` after the
  owner, with `(stale)` at 30 minutes or older. JSON retains the timestamp.
- `add` and `set` accept `--estimate N` (AI dev minutes, integer ≥ 1) or `--estimate none` to clear it.
  `--comment TEXT` appends a comment, even by itself on `set`. Creating or moving a ticket into `blocked`
  (waiting for the user or an external dependency) or `canceled` (dropped) requires a comment, else exit 1.
  `comment ID TEXT... [--by user|lead|dev]` joins words with spaces and defaults to the lead.
- `add` and `set` accept `--depends-on T-12,T-13` to replace the direct dependencies or `--depends-on none`
  to clear them. The optional `depends_on` list defaults to empty. Keep the first occurrence of each ID
  in order. Unknown IDs in this project, self-dependencies and cycles fail with exit 1.
  Dependencies leave status unchanged.
- Each ticket in JSON includes two computed lists, never stored. `waiting_on` contains dependencies
  whose status is anything except `done`, including `canceled`. `blocks` lists open tickets that directly
  depend on this one, in file order. Text `list` and `show` mark waiting tickets with `waits on T-12, T-13`
  and flag cancellations with `⚠ T-12 canceled`. `show` also prints `blocks T-20` when applicable.
- `progress PCT [--ticket ID] [--json]` clamps an integer to 0–100. With no ID, update every `doing` ticket
  whose `dev` matches the current worktree's `orbit/<slug>` branch (exit 1 without a match). Record
  `progress`, `progress_at`, `progress_by` (`dev` on that branch, `lead` for an explicit ID elsewhere),
  `progress_dev` (current slug or null) and `progress_round` (current `dev_round`, default 1).
  Refuse an explicit ID bound to another slug on a dev branch. Keep board order and notifications intact.
  JSON returns the updated tickets as an array. The UI only shows reports for the assigned dev's
  current slug and round in doing or blocked. Hide older reports without attribution.
  Clear the report and advance its round on a change of dev, assignee or kind, on return to todo
  or doing, on fresh launch or on successful delivery of a new turn in doing. Pausing preserves progress.
- Every ticket in JSON includes computed `spent_min`, never stored. Sum elapsed time in `doing` over
  status history, excluding pauses from `paused` to `resumed` or read time for an open pause (`paused_at`).
  Count idle time and waits while unpaused in doing. Start at creation if created in doing. Round down
  to whole minutes after summing. Text `list` and `show` include time and progress when available
  (`est 20m · time in doing 14m · progress 40%`). `show` also prints all comments.
- `stats [--json]` lists every `done` ticket. Each JSON row has `id`, `title`, `estimate_min`, `spent_min`,
  `ratio` and four computed flow fields. Only tickets with an estimate and at least one minute in `doing`
  contribute to `summary.count`, `median_ratio` and `multiplier`. Other rows have a null ratio. The multiplier
  is the median ratio of unpaused time in doing to estimate, or 1 without samples
  (`median ratio n/a · suggested multiplier 1.00`). Recompute historical ratios with pauses excluded.
  - `lead_min` runs from creation to the last move to `done` (zero if created and left done). `queue_min`
    sums time in `todo` before the first `doing` (zero if started in `doing`, null if never started).
    `review_min` sums all time in `review`. `rework` counts returns from `review` to `doing` or `todo`.
    Round durations down to minutes after summing.
  - `summary.flow` gives the done `count`, `median_lead_min`, `median_queue_min`, `median_review_min`
    (whole minutes rounded down, skipping nulls), `p90_lead_min` (nearest rank from five tickets),
    `review_share` (median review divided by median lead), `rework_count` (tickets with any return)
    and `rework_rate` (that count divided by done count). Unavailable figures are null.
- Both the lead and the user can park tickets with `add TITLE --status backlog` or `set ID --status backlog`.
  The lead ignores parked tickets until the user moves them to `todo`. Parking clears `now` priority and any
  pause, recording both changes in history. A user's Force now on a parked ticket moves it to `todo` first.
  Blocking and canceling also clear priority and pause. Force now by the user unblocks to `todo` first.
  Reopen a closed ticket (`done` or `canceled`) before forcing or pausing it.
- `set ID --priority now` puts a ticket first. Clear it with `--priority none`. Both list formats put
  `now` tickets first, keeping file order within each group. Text marks them `NOW` after the ID.
  `show ID` prints `created_by`, `priority`, `paused_at` and `notified_at` when set.
- `set ID --paused yes|no` sets or clears `paused_at` without interrupting the dev or notifying the lead.
  Text marks paused tickets `PAUSED` after any `NOW` marker. JSON includes the stored timestamp.
- File format `{"version": 1, "next": 1, "tickets": []}`. Each ticket has `id` (`T-<next>`, then increment),
  `title`, `detail`, `assignee` (`lead` by default, `dev` or `user`), `status` (board order `backlog`, `todo` by default,
  `doing`, `blocked`, `review`, `done`, `canceled`), `dev` (slug or null), `created_at`, `updated_at` and `history`.
- Optional `dev_number` stores a positive integer. On launch or reuse, update it on unpaused, open Dev tickets
  with that exact slug, preserving history, timestamps and notifications. Closed tickets keep their number.
  `set --dev SLUG` takes the number from the matching live dev of this project when available.
  Keep the number after stop and clear it on reassignment if the new dev has no number.
  Text `list` and `show` display `(Dev #2 · slug)` when numbered and `(dev: slug)` otherwise.
- Optional v1 fields include `estimate_min`, `progress` (integer 0–100) and `progress_at` (last progress timestamp).
  They default to null except `created_by` (default `lead`) and `comments` (default empty list). Comments are
  `{at, by, text}` oldest first, with a UTC timestamp, author (`user`, `lead` or `dev`) and 1–4000 trimmed characters.
  A ticket is paused while `paused_at` holds a UTC timestamp (`YYYY-MM-DDTHH:MM:SSZ`). Missing or null
  means unpaused. Closing a ticket clears `paused_at` with a `resumed` entry.
- Changes to assignee, status, dev, priority, `estimate_min` or `depends_on` append `{at, by, field, from, to}` (`by` is `lead`, or `user`
  with `--by user`). Pause and resume use fields `paused` and `resumed` with the old and new `paused_at`
  values. `--by user` also records title and detail changes. Times use UTC ISO-8601 seconds with
  `Z`. Replace the file atomically, preserving unknown keys, two-space indentation and final newline.
- **One writer protocol.** Every change, the lead's and the view's, is a `orbit-ticket` command holding an
  exclusive `flock` on the `.orbit` directory across read, change and replace; the view never writes
  `tickets.json` or `learned.md` itself (it runs `python3 <appHome>/mods/orbit/bin/orbit-ticket` by absolute
  path). Before any write the IDs must be unique and `next` above every ID number; otherwise the command
  fails and leaves the file untouched. `.orbit`, `tickets.json` and `learned.md` are never followed through
  a symbolic link (the command fails instead), and only regular files are read.
- Exit codes: 0 done, 1 error (invalid file, links, I/O), 2 usage, 3 unknown ticket, 4 refused by the
  ticket's state (forcing or pausing a closed ticket or one staying in backlog or blocked, an empty user
  title, or `enqueue` of a replaced notification).

### Decisions on the Board

Each ticket may own a `decisions` array. The owning ticket comes first in `linked_tickets`.
Allocate project-wide `D-n` IDs above the largest existing number under the ticket lock. Never delete
a decision. Its revision starts at 1 and increases on every change.

```json
{
  "id": "D-1", "question": "Which export format?",
  "options": [{"label": "CSV", "cost": "No formatting"}, {"label": "XLSX", "cost": "One extra day"}],
  "recommended": "CSV", "why": "Works with the current importer",
  "linked_tickets": ["T-2", "T-3"], "wait": true, "kind": "user_choice",
  "status": "open", "revision": 1, "answer": null, "answer_text": null,
  "answered_at": null, "defer_until": null
}
```

- `decide add T-2 "Which export format?" --option CSV "No formatting" --option XLSX "One extra day"
  --recommend CSV --why "Works with the current importer" [--link T-3,T-4] [--wait]
  [--kind user_choice|external_wait] [--category KEY[,KEY...]] [--user-limit QUOTE]`
  prints the ID. Labels are unique. Supply at least one option.
  `decide list` shows open decisions, `--all` includes all statuses. All decision
  commands accept `--json`. A write returns the decision, a list returns an array.
- Store the applicable keys in `categories`. Use the keys from `orbit-dev decisions`
  plus `integration` with `--integration merge|push` (default `merge`, stored in
  `integration`). This key is on when the current level reaches the required level.
  At Local, refuse new lead questions requesting a push (exit 4). Existing questions stay
  readable and can still be resolved. Explicit user limits and user-created questions stand.
  Legacy `--integration auto` meant a flagged repo change. Keep that metadata on disk
  and check `repo_changes` for old commands and stored questions.
  For every open `user_choice` from the lead, with or without `--wait`, refuse without
  writing (exit 4) if all named keys are on. With no keys named, refuse if all decision
  switches are on and require `--category` if only some are on. Missing or unreadable
  settings allow questions.
- Reserve `external_wait` for steps only the user can perform. An open user choice
  may quote an explicit restriction in `user_limit` with `--user-limit`. Neither exception
  covers uncertainty or sensitivity. The Board marks its own questions with `--by user`
  (`created_by: "user"`). They bypass delegation and stay with the user.
- `decide take D-1 --revision N [--why TEXT]` checks the open lead choice under lock.
  All its categories must now be enabled. Supply `--category` for legacy questions.
  Stored categories and required levels cannot be replaced. Reject stale, resolved,
  still deferred, user-created, external or user-limited questions. Keep the ID and
  links, save the previous revision, status, wait, reason and deferral in `history`,
  increase the revision and adopt the recommendation as below. Preserve the reason
  unless replaced. Only this wait clears. OK and Revert remain available.
- `decide add … --decided-by-lead LABEL` records a resolved `user_choice` before acting.
  LABEL must equal the recommended option. Reject `--wait` and external waits. Store
  `status: "decided_by_lead"`, `wait: false`, the chosen label in `answer`, the reason in `why`,
  equal UTC `created_at` and `answered_at`, and null `acknowledged_at`. No notification or wait.
  Board reads keep lead decisions available even on closed tickets. **Decided by lead** shows
  unreviewed choices by default. **Show all** includes acknowledged and reverted choices.
- **OK** runs `decide ack D-1 --revision N` to stamp `acknowledged_at` in UTC without notifying.
  **Revert** requires confirmation and runs `decide revert D-1 --revision N --queue FILE`.
  Both require a current `decided_by_lead` revision under lock (exit 4 on stale or repeat).
  Even after OK, Revert marks the choice `reverted`, stamps UTC `reverted_at` and sets
  `revert_ticket` to a new user-created Dev change in `todo` titled `Revert D-1: <question>`.
  Its `reverts_decision` and `linked_tickets` record the original IDs without adding dependencies.
  Detail includes those IDs, the choice, reason and all options with costs. Save both changes
  together and queue the follow-up as a normal user `new` event. Its queued title is just
  `Revert D-1` to keep project-supplied question text out of terminal input. Never undo code directly.
- While open or deferred, `--wait` appends the ID to each linked ticket's computed `waiting_on`.
  Answer or drop removes just that wait. Keep statuses, pauses, manual blocks and dependencies intact.
  Closing a linked ticket returns a warning with unresolved IDs. Board reads always include their owners,
  even with `--done 0`. The Board's `boardView` also accepts `decisions`. Its `showDecisions` boolean
  includes deferred and resolved decisions when true. A close returns `unresolved_decisions` in JSON
  when any remain.
- `decide answer D-1 --revision 1 --option CSV [--text TEXT]` records the exact label in `answer`,
  optional verbatim text in `answer_text`, status `answered` and UTC `answered_at`. With only `--text`,
  `answer` is the verbatim text. Use `--defer-until YYYY-MM-DD` instead to set `deferred` until
  that future local date. Reads count due decisions as open without a write. `decide drop D-1
  --revision N` sets `dropped` without authorizing work. Both require the current revision and an
  unresolved decision under lock (otherwise exit 4). Comments never resolve a decision.
- Board and Brief share one decision draft. Starting a different decision or leaving **To decide**
  dismisses an inline Later, Drop or Revert confirmation without writing. Other open questions
  keep their actions. A new question or answer stays in its dialog until saved or canceled.
  If the answer revision changes, preserve the draft and disable sending until the user reopens it.
- Board answers and drops pass `--queue FILE`. Their private events use the decision ID, kind
  `answer` or `drop`, the new revision, `title` (question), `assignee` (user), `linked_tickets`,
  `answer` and `answer_text`. They are independent of ticket notifications and other decisions.
  After ticket events, `next` verifies the stored decision against the private event. `ack` removes only that queued
  revision. Without a queue, CLI changes are local records only. Deferral sends nothing.

### Investigations and implementation

- `add` and `set` accept `--kind change|investigation`. Missing `kind` means `change` on v1 tickets.
  Record kind edits in history. List and show mark investigations. Give each investigation a unique
  run slug in `dev`, including for lead-owned research.
- Start the dev and use `ask`. For an investigation in doing or review, `ask` and `run` expect
  `<root>/.orbit/runs/<slug>/report.json` by default. Its `report` is the absolute path of a
  nonempty UTF-8 Markdown file directly in that directory (`.md`, at most 1,000,000 bytes for the editor).
  Reject links and non-regular files. Missing or invalid deliverables fail the expectation (exit 1).
  No commits or diff are required. Even a successful `run` keeps the investigation dev alive.
- On review or conversion, save the validated absolute Markdown path in `investigation_report`.
  Preserve it across dev changes. A missing or invalid report must still allow review for diagnosis.
  A new investigation round in doing uses its own run. Legacy investigations use the slug until
  the path can be saved. Converted changes read the saved Markdown even after report.json is replaced.
- `orbit-ticket report ID` validates the files on demand and returns `{root, report, token}`.
  The token binds confirmation to that ticket and report snapshot. Open report uses the Orbit editor.
  Review actions remain visible even with a live dev or no remaining worktree.
- Only after the user's go, `implement ID --confirm TOKEN --queue FILE` rechecks the snapshot under
  the writer lock. Require an unpaused investigation in review with no unmet dependencies. Convert it
  in place to a `change` in `todo`, clear progress, keep its dev, history and dependencies, and save
  the absolute Markdown path as `investigation_report` for the new brief
  (`.orbit/runs/<slug>/implement.md`) before replacing report.json.
  A user edit cannot substitute `set --kind change` for Implement in review.
  This command acts as the user and queues `implement` (before `comment`) through the private
  notification protocol below. Leave the
  ticket in review if the private queue cannot be written.
  Only the delivered user action conveys approval from this flow. Separately, an explicit
  instruction or enabled `investigations` allows the lead to convert a ready review with
  `set --kind change --status todo` as lead and preserve the report path in a comment.
  A file or recommendation alone never grants approval. Away investigations remain report-only.
- For the new brief, `orbit-dev ask <slug> --if-clean <original-base-oid> ...` requires the idle
  dev in the original worktree, on its own branch, with a clean index and working tree, and both
  HEADs (worktree and main checkout) still at the original base. Otherwise send nothing and restart
  from the Markdown report in a fresh worktree, preserving any experiments.

### The user's notifications (Tickets view → lead)

- `add`, `set`, `done` and `comment` with `--by user` are the view's actions. Each notification sets
  `notify_lead` and increments `notify_rev`, even for another notification of the same kind.
  Adding queues `new`, closing queues `close` and reopening for active work queues `reopen`. Force now queues
  `now` and resumes a paused ticket. Repeating Force now alone while `now` is pending changes nothing.
  After delivery it queues a new revision. Pause and Resume queue `pause` and `resume`.
  Blocking queues `blocked`, canceling queues `cancel` and
  unblocking to `todo` or `doing` queues `resume` (Force now queues `now`). A user comment outside backlog
  queues `comment` unless the same action already notifies. Include the action's comment in that event.
  A user reassignment also appends `- YYYY-MM-DD · "<title>": <from> → <to> (set by the user)` to
  `learned.md` (created with `# What Orbit learned`). Without `--by user` the CLI never changes
  `notify_lead` or `notify_rev`.
- Adding a backlog ticket is silent. Moving an existing ticket into backlog queues `pause` immediately
  to tell the lead to leave it alone, without interrupting the dev or setting `paused_at`. Only `pause`
  can be delivered while parked. Moving it to `todo` queues `new`, or `now` for Force now.
- `--json` on `add`, `set`, `comment` and `done` prints
  `{id, root, changed, notify: {kind, revision} | null, queued, dev, dev_number?, activity, spent_min, waiting_on, blocks}`
  (`root` is the resolved project root).
- **Trust boundary.** A pending `notify_lead` in `tickets.json` is never enough: the file travels with the
  project (clone, pull, checkout). The mod delivers only events in the user's private queue
  `<appHome>/data/orbit/ticket-queue.json` (outside every checkout, under `ticket-queue.json.lock`):
  `{"version": 1, "events": [{root, id, kind, revision, title, assignee, at, outcome?, comment?}]}`, at most one per
  `root` + `id`. `--queue FILE` on `add`/`set`/`done`/`comment` records the event under both locks (tickets, then queue).
  The message uses the queued title, assignee and optional comment from that action.
- Before pickup, a user edit with `--queue` supersedes a matching private `new`, `now`, `reopen` or
  `implement` request. Reassigning between Dev and Lead keeps the request under a new revision with
  the new assignee. Keep the private title and comment unless the user supplies replacements.
  Assigning to You, canceling, closing or parking the ticket withdraws the pending request silently,
  without stamping `notified_at`. After pickup the usual cancel, close and backlog notifications apply.
  Reassignment alone never creates a request from an imported or acknowledged notification.
- For an explicit Pause, the view queues the event only after its interrupt. It captures the dev terminal's
  address at the click (live, role `dev`, name `dr-<slug>`, same `orbit.project`), saves with
  `set ID --paused yes --by user --json` (no `--queue`), then rechecks that address. It runs
  `hc interrupt <address>` only if the terminal is still live, `working` and belongs to the same dev and project.
  It then runs `enqueue ID --kind pause --revision N --outcome O`,
  O one of `interrupted`, `not-working`, `not-running`, `unverified` (the terminal changed identity), `failed`.
  For a pause with a comment, pass the same `--comment TEXT` to `set` and `enqueue`. Only `set` appends it.
  The lead is told exactly that outcome; the view shows an error for `failed` and `unverified`.
- `next --queue FILE` prints the first deliverable event of the project as
  `{id, kind, revision, title, assignee, outcome, comment?}` or `null` if none. The ticket must still
  have that `notify_lead` and `notify_rev`. Pickup requests also require a matching Lead or Dev assignee
  and an unpaused ticket in `todo`, `doing` or `review`. Implement still requires a change in `todo`.
  While blocked or canceled, only the matching status event and comments are deliverable.
  Leaving either status invalidates its status event. Order is `now`, `cancel`,
  `pause`, `blocked`, `close`, `resume`, `reopen`, `implement`, `comment`, `new`, then oldest ticket. Drop undeliverable
  events of this root from the queue.
- `ack ID --kind K --revision N --queue FILE` (after delivery) clears `notify_lead` and stamps
  `notified_at` only if that exact event is queued and the ticket still holds that kind and revision; it
  removes the event either way and prints `{"acked": true|false}`. A newer notification stays pending.
- `board [--queue FILE] [--done N]` is the view's read: `{root, path, tickets, omitted_done}`, tickets
  without `history`, closed tickets limited to the N (default 100) most recently updated (a closed ticket with a
  pending notification is always included), and `notify_queued` (bool) on tickets with a pending
  `notify_lead`. The view shows a pending notification that is not queued as **not sent** (it came with the
  project files) and never delivers it.
  When displayed tickets reference omitted dependencies, `omitted_dependencies` maps those IDs to
  `{title, status}` for the List and Board tooltips. **Hide waiting** filters only the Board.
- Delivery (main.js): the lead must be observed `idle` or `done` for 1.5 s (blocked, working or unknown
  restarts the wait), with the layout settled and the tab on screen. After a send, the next one waits for
  that message's turn: `working` seen, the terminal's `turn` counter changed, or 30 s at most. It rechecks
  readiness just before `hc send`. For pickup requests it rechecks the ticket revision, kind, status
  and assignee after `next` and names the assignee in the message. It asks the CLI for the next event
  only when the queue file changed (a failed answer is retried after 10 s).
- The New ticket form defaults to **Dev** and `backlog`. The CLI's `add` defaults remain `lead` and `todo`.
  The Board and List shortcut runs the same user status change as saving `todo` in the editor.
- A queued request the lead has not picked up yet shows **queued**. For an unpaused `doing` ticket
  assigned to a named dev with no live terminal, the view shows **dev starting** for two minutes after
  the slug was assigned (comments leave this unchanged), then a static **dev stopped** pill. A previously
  seen terminal that disappears shows **dev stopped** at once, even while a request is queued.
- When a turn ends without the `--expect` file and an open, paused ticket names that dev,
  `orbit-dev ask`, `run`, `reply` and `wait` exit 5 and print the ticket ID on stderr. Even `run` keeps the
  dev open without `--keep`.

### Away mandates and return summaries

**I'm away** is a user action for one canonical main checkout. The private v1
`ticket-queue.json` holds an optional `away` map keyed by that root. Keep the mandate
and its user notification in one atomic replacement under the queue lock. Every queue
writer preserves the map. Never import these records from project files or store them there.
Each value is a list in start order. Only the last entry can authorize work. Keep earlier
pending summaries when starting again. Example entry (times are Unix seconds)

```json
{"id":"M-3","revision":1,"started_at":1797497000,"until":1797500600,
 "tickets":["T-2","T-5"],"max_concurrent":2,"note":"Check the import first",
 "stopped_at":null,"returned_at":null,"summary":null}
```

- `orbit-dev away show` returns JSON with `root`, `mandates` (including computed status
  `active`, `expired` or `stopped`) and `ready` tickets (empty with `error` on a Board failure). All actions accept `--root DIR`.
  `start --tickets T-2,T-5 --until SECONDS --max-concurrent N [--note TEXT]` rechecks a
  nonempty, explicit subset of ready Lead or Dev todo tickets under the ticket lock. Exclude
  pauses, unmet dependencies and decision waits. Each ready ticket includes a `snapshot`
  (SHA-256 of its ID, creation time, title, detail, owner and kind). The dialog sends selected
  snapshots in ticket order via `--snapshots HASH,HASH`. Reject stale selections. Store each
  selected title and snapshot in `scope` keyed by ID and check again at dispatch. On show,
  each mandate lists `changed` IDs with a missing or different snapshot. Board reads with
  the private queue keep selected tickets available for links even beyond the closed limit.
  Require a future deadline and a positive safe integer limit. The dialog defaults to the
  project cap when set. Otherwise it tracks the number of selected Dev tickets (minimum 1)
  until the user edits the field. Allocate the next project M-number. Refuse overlapping
  mandates. The note can only narrow scope.
- `stop M-3 --revision 1` ends an active mandate immediately. Start and Stop queue
  `away` and `back` with M-ID, revision, `until`, user assignee and timestamp. Replace
  the previous event for this mandate. Deliver ahead of ticket requests, even when hidden.
  Match against private state on next, suppress expired starts and ack only the exact event.
  Never send notes or titles as terminal input. Expiry never impersonates the user.
- End authority at the earlier of Stop and the deadline, even offline. On scan enqueue
  one `away-ended` hint per ended mandate (M-ID, empty instance, deduplicate via
  `watch.away`), including after reload. Wake off still allows these return reminders alone.
  A reminder never authorizes dispatch. Leave existing turns running.
- While active, `orbit-dev start|run|ask|reply` require `--mandate M-3`. Recheck the
  project, deadline and current slug's open tickets (all selected, unpaused Dev tickets
  in todo, doing or review with no waits). Apply both concurrency limits under the
  number lock on launch (exit 75 when full). An ended or superseded ID never works.
  After Stop or expiry, ordinary dispatch waits for **Resume normal dispatch**
  (`away resume M-3`) or a new mandate. Resume grants no new work.
- `summary M-3 --revision N --verified TEXT --integrated TEXT --failed TEXT --decisions TEXT`
  records those four fields once after the end. Use ticket and decision IDs for Board links.
  A lead comment beginning with `Flagged:` marks the card in Board and List. At summary time
  collect new such comments on selected tickets during the mandate into optional `summary.flagged`
  with ticket IDs. Preserve fractional seconds in flagged comments' UTC `at` and the mandate's
  Unix `started_at` and `stopped_at` to distinguish flags just before and after the mandate.
  Flags are informational and grant no authority.
  Stop and summary each increment the revision. Resume stamps `returned_at` independently
  so it cannot invalidate a pending summary. Keep the latest card until the next start.

### Private project events and `orbit-watch`

`state.json` → `projects[<root>].lead.watch` is a boolean, on when absent. **Settings → Lead →
Wake on events** applies on Save and stays with the project. Off suspends collection
and delivery except for away return reminders. Pending work survives and is checked again on enable. User notifications are independent.

Each main checkout has one private file under `<appHome>/data/orbit/events/<key>.json`.
The key is the lowercase SHA-256 hex of the canonical absolute root encoded as UTF-8. Writers hold
an exclusive flock on the sibling `<key>.json.lock` through read, update and atomic replacement
(mode 0600). Never import an event file from the checkout. Preserve other producers' fields and kinds.

```json
{
  "version": 1, "root": "/abs/root",
  "events": [
    {"id": "T-7", "instance": "f29c", "kind": "dev-ended", "revision": 8, "at": 1797497030}
  ],
  "next": 9,
  "claim": {"token": "random", "until": 1797497160, "events": [
    {"id": "T-7", "instance": "f29c", "kind": "dev-ended", "revision": 8, "at": 1797497030}
  ]},
  "delivered": [{"id": "T-5", "instance": "", "kind": "ready", "revision": 7,
                 "at": 1797496900, "delivered_at": 1797497000}],
  "last_woken": 1797497000,
  "watch": {"tickets": {}, "devs": {}}
}
```

- Times are Unix seconds. `events` holds pending entries in revision order. One entry per
  (root, ticket ID or empty string, dev launch instance or empty string, kind). A new transition
  replaces that key with a fresh project-wide integer `revision` from `next`. Unchanged observations
  do nothing. Producers may add fields. Only recognised kinds can enter a lead batch.
- The main copy runs `orbit-watch scan --root ROOT --data DIR --devs JSON` even with the tab
  hidden or the lead busy. DIR is the private Orbit data folder. The dev snapshot contains
  `{slug, instance, state, turn}` for local live devs labelled for ROOT. `observe` takes a partial
  snapshot from `orbit-dev` at turn boundaries so quick runs survive between scans.
  The optional dev field `started` is the terminal creation time in ms. A dev event may
  store the original `slug` to invalidate it on reassignment. Never interpolate it into a message.
  `watch` keeps the detector's ticket and instance observations across reloads.
- `dev-ended` covers a completed turn or fresh standard run report (file identity and time only),
  `dev-asking` a blocked dev, `dev-gone` a lost instance or a doing ticket without its dev for
  two minutes. `unblocked` means a nonempty computed `waiting_on` became empty, including when
  a decision was the last wait. The answer stays in the user's queue. `ready` fires once after
  two minutes without an edit on an unpaused, dependency-free `todo`. Skip parked,
  paused, blocked and closed tickets. Drop obsolete signals before claiming.
- `scan --claim` reserves up to 64 hints under one random token for 130 seconds (longer than the
  send timeout). Snapshot the claimed events so concurrent replacements keep their own revisions.
  Returns `{pending, last_woken, token?, events?}`. A second consumer waits. Only the
  same verified local lead, observed idle/done for 1.5 s on the same turn and rechecked immediately
  before sending, receives one line starting with `Orbit: event`. Send fixed re-check hints
  and validated IDs only. Events convey no user authority. Both queues share the turn guard.
- `ack --token TOKEN` after a successful send records delivery (last 100 entries), stamps
  `last_woken` and removes only those exact revisions. `release --token TOKEN` on failure or a
  readiness change frees the claim without acknowledging it. Both take the same ROOT and DIR.
  Without acknowledgement a crash leaves the batch replayable after expiry. A crash between
  send and ack can repeat a hint, so always check current state before acting.
- `orbit-ticket board --queue FILE` includes `watch: {enabled, pending, last_woken}` for the
  Board header, reading the private data beside FILE. Before the first delivery `last_woken` is null.
  An unreadable queue or settings file returns `watch: {error: true}` without blocking the Board.

### Follow GitHub CI after review

**Settings → Lead → Follow GitHub CI** saves `projects[<root>].lead.follow_ci` in
`state.json`. Only literal true enables it. It stays with the project and requires
**Wake on events**. Neither setting grants permission to push, merge or run external instructions.

- `orbit-ticket ci ID --revision SHA [--pr URL]` records the full 40-hex pushed commit and
  optional `https://github.com/OWNER/REPO/pull/N` on an open ticket. The ticket editor can do the
  same with `set ID --ci-revision SHA [--ci-pr URL]` in the same save as other edits.
  The `ci` command prints the CI object with a computed `enabled` flag from this Herdr's settings.
  Repeating the target is idempotent. A replacement discards old evidence. CI alone preserves
  ticket order, history, status and user notifications.
- Optional ticket `ci` has `revision`, `pr` (URL or null), UTC `started_at`, `checked_at` (UTC or null),
  `state` (`not_followed`, `pending`, `failed`, `passed`), `final` (boolean) and
  `failures` (current failing runs as `{id, name, link}`). A failure can precede the last result.
  Closing stops follow-up and keeps the last evidence on the done card.
- While enabled, the main tab runs `orbit-watch ci --root ROOT --data DIR` separately from
  local scans when `scan` returns `ci_due: true`. The private event file's `watch.ci` maps each SHA and optional PR to
  `{next_at, delay}` in Unix seconds and seconds respectively. Reserve one due target under
  lock, share one lookup among matching tickets and release locks before running Git or gh.
  Poll at most every two minutes per target, backing off on errors up to 30 minutes.
  Only read github.com check runs with authenticated gh. A PR must match a GitHub remote
  and still point at this SHA. Without a PR, prefer GitHub origin, otherwise require one
  unambiguous GitHub repository. Empty results stay pending. Stop on all checks final,
  a moved PR head, closure or 24 hours from registration. Respect pauses and parked tickets.
- Recheck settings, target and open state under lock before publishing. Each newly failing
  run queues a private `ci-failed` event with `sha`, `pr`, `name`, `link` and the run ID as
  `instance`. Drop obsolete failures before claiming. The lead receives a fixed hint with
  ticket ID only and reads evidence with `orbit-ticket show ID`. No external text enters
  terminal input.

## Status: `orbit-status` (read by the mod's headers)

The main copy holds status batches and the displayed dev in memory per space. It forgets the
displayed dev on detach or pane loss and releases the space's data on close. Only a numeric redraw
revision (`orbit.rev`) is published for these changes. On startup the mod clears the old
`orbit.status.*` and `orbit.shown` records in Herdr's persistent shared store.

`orbit-status <terminal>...` prints one JSON object: `{ "<terminal address>": Status, ... }`, never fails
(unknown fields are `null`), and answers in well under a second (it is called every few seconds per tab).

```json
{
  "engine": "pi-bolt",
  "session_id": "…",
  "model": "provider/model-id",
  "model_label": "Model label",
  "model_default": "Default model label",
  "effort": "high",
  "context": { "used": 92000, "window": 200000, "percent": 46.0 },
  "tokens": { "input": 0, "output": 0, "cached": 0, "total": 0 },
  "cost_usd": 1.60,
  "state": "working",
  "place": { "cwd": "/abs/repo/.orbit/worktrees/fix", "root": "/abs/repo/.orbit/worktrees/fix", "repo": "/abs/repo",
             "repo_name": "repo", "branch": "orbit/fix", "worktree": true },
  "updated_at": 1797497030,
  "dropped_args": null
}
```

Sources: the terminal's foreground process tree (`hc get <addr> --json`) must be Pi-Bolt. Its session
JSONL is read from `($PI_CODING_AGENT_DIR || ~/.pi/agent)/sessions/--<encoded-cwd>--/*.jsonl` (or
`PI_CODING_AGENT_SESSION_DIR` / `--session-dir`), matched by `--session-id`, `--session` or the
newest file since launch. Records: `session` (`id`, `cwd`), `model_change` (`provider`, `modelId`),
`thinking_level_change` (`thinkingLevel`), and assistant `message` entries (`provider`, `model`,
`thinkingLevel`, `usage` with input/output/cacheRead/cacheWrite/totalTokens and `cost.total`).
Reads are incremental and cached in `$XDG_CACHE_HOME/orbit/pi-status-cache.json` (up to 64 files).
The catalog comes from `$PI_CODING_AGENT_DIR/models-store.json` plus `pi-bolt --list-models`, cached a
day in `$XDG_CACHE_HOME/orbit/pi-bolt-models.json`. `enabledModels` in Pi-Bolt's `settings.json`
pin the model choices. Missing or ambiguous matches leave session fields unknown.

- Optional `dropped_args` names a launcher when a recognizable running Pi-Bolt lacks the argument
  recorded at launch (`--session`, `--append-system-prompt`, `--model`, `--thinking`). A lead also
  needs a live registration for that terminal and launcher. Unreadable or unrecognized processes,
  direct commands and launches without a recorded argument produce no warning.
- `model_default` is the default label from Pi-Bolt's `settings.json` (`defaultProvider`,
  `defaultModel`, `modelThinkingLevels`), even during a session with a different model. `model` is the
  session's provider/model ID, else `--model`, else the settings default. `model_label` is its catalog
  label. Missing effort can also fall back to the settings default.
- `effort` comes from the session's `thinking_level_change` or assistant message, then `--thinking`.
- `context` = input + cacheRead + cacheWrite of the last assistant usage, divided by the catalog
  context window (default 200000). `tokens` accumulates input, output, cached and total tokens across
  assistant messages; `cost_usd` accumulates `cost.total`.
- `state` is Herdr's reported state (`working`, `idle`, `done`, `blocked`, `error`).
- `place`: where the session works, from the terminal's cwd (`foreground.cwd`, else `cwd`): `root` = the checkout
  holding it (the folder with `.git`), `repo` / `repo_name` = the repository's main checkout (also for a linked
  worktree), `branch` = the checked-out branch (else the short detached commit), `worktree` = a linked worktree.
  Read from the `.git` files, no git process. Outside a repository only `cwd` is set; `null` when the cwd is unknown.

### `orbit-status defaults [--engine pi-bolt] [--json]`

Predict the model and effort of a new session without model or effort flags. Prints JSON with or
without `--json`, exits 0 and writes no cache.

```json
{
  "engine": "pi-bolt",
  "model": "provider/model", "model_label": "Model", "effort": "high",
  "source": {"model": "settings", "effort": "settings"}
}
```

Pi-Bolt uses `defaultProvider`, `defaultModel` and `modelThinkingLevels` / `defaultThinkingLevel`
from `$PI_CODING_AGENT_DIR/settings.json` (`settings`). Each missing value falls back to the newest
usable session JSONL (`last_session`). Unavailable values and labels are null, with source `unknown`.

### `orbit-status models [--engine pi-bolt] [--refresh] [--details] [--enabled] [--json]`

Prints `[{"id": "…", "label": "…"}]`. With `--details`, prints an object with `models`, engine-wide
`efforts`, `effort_fallback`, `source` and `enabled_models`. Metadata merges Pi-Bolt's
`models-store.json`, `models.json`, `pi-bolt --list-models` and `settings.json` (`enabledModels` and
`modelThinkingLevels`). Each model supplies `id`, `label`,
`efforts` (the thinking levels when the model reasons, empty for Default only), `window` in tokens and
`enabled`, plus `max_output`, `input` modalities, `cost` (`input`, `output`, `cache_read`,
`cache_write` in USD per 1M tokens) and `default_effort` when known. With known cost, entries also
carry `cost_blended` ((input+output)/2) and a computed `tier` (`low` ≤ $1.5, `mid` ≤ $6, `high`
above). Enabled models sort by blended cost ascending (unknown cost last). With `--details`, entries
carry `active_devs` and the result `provider_active`: live dev counts per model and provider from
Herdr's `orbit.model` labels, omitted when Herdr is unreachable.
`--enabled` restricts the list to Pi-Bolt's `enabledModels` when non-empty (falling back to the full
catalog when unset). `--refresh` clears the cached `pi-bolt --list-models` result. Settings rereads
lists asynchronously on open and when refreshing.
When `enabledModels` is non-empty, `orbit-dev start` / `run` validates an explicit `--model` flag
against it (resolving a unique bare model name to its `provider/model` ID) and exits 2 if unlisted.
`--model auto` or `--tier low|mid|high` routes to an enabled model instead; it exits 2 when
`enabledModels` is empty or no enabled model falls in the tier.
The effort vocabulary is `off`, `minimal`, `low`, `medium`, `high`, `xhigh`, `max`.

## `orbit-open [--menu] [--home DIR]`

Open or show the Orbit tab. `--home DIR` sets `HERDR_APP_HOME` for every `herdr-app` call, including
launcher checks and closure. Without it, inherit the environment.
Only the New tab launcher should pass `--menu`. Close its disposable tab
only after successful opening and only if the same tab contains just `$HC_TERMINAL_ID` before and after.
Without this flag leave the calling tab open. An unreachable Herdr returns 1.

## `orbit-restart-lead [TERMINAL]`

Asks the Orbit mod to restart a lead on its session with the saved settings, like Settings > "Save and restart
lead". TERMINAL defaults to `$HC_TERMINAL_ID`, so a lead can restart itself. Writes
`$HERDR_APP_HOME/data/orbit/restart.json` `{"terminal", "at"}` (epoch ms) via atomic replacement
of a unique, private JSON file. The mod showing that lead ignores requests at least 10 minutes old
and adds `"done"` only after accepting the request for that terminal.
While a restart runs, the newest further request remains queued for the same terminal. Requests never
transfer to a replacement terminal.

A request at an owned shell starts the lead with the saved settings and no interrupt, subject to
the same **Start anyway** check outside Git. Returning to
the shell while waiting cancels the request. Start lead supersedes any queued request.
For a running lead, CLI and Settings restarts require 1.5 seconds of observed `idle` or `done`
on the same live lead within 60 seconds of acceptance. A timeout cancels the restart with a notice.
A new turn, `working`, `blocked`, missing or unknown status resets the wait. The mod reloads saved
settings and checks readiness again after session lookup before sending the interrupt. After one
interrupt it polls every 75 ms for up to ten seconds for two consecutive observations of the
terminal's interactive shell, then checks again just before sending. If verification fails it shows
a notice and sends no launch command.
