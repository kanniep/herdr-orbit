"""Tests of bin/orbit-dev: Pi-Bolt settings, argv, labels, context and lead helpers."""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import shlex
import subprocess
import sys
import types
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

_PATH = Path(__file__).resolve().parent.parent / "mods" / "orbit" / "bin" / "orbit-dev"
_loader = importlib.machinery.SourceFileLoader("orbit_dev", str(_PATH))
_spec = importlib.util.spec_from_loader("orbit_dev", _loader)
cd = importlib.util.module_from_spec(_spec)
sys.modules["orbit_dev"] = cd
_loader.exec_module(cd)


@pytest.mark.parametrize("name, expected", [
    ("selftest", "dr-selftest"),
    ("dr-x", "dr-dr-x"),
    ("dr-" + "x" * 26, "dr-dr-" + "x" * 26),
    ("a" * 29, "dr-" + "a" * 29),
    ("fix_login-2", "dr-fix_login-2"),
])
def test_term_name(name, expected):
    got = cd.term_name(name)
    assert got == expected and len(got) <= 32 and not got.endswith("-")


@pytest.mark.parametrize("name", ["///", "Fix Login/Bug", "dr-x/y", "a" * 30, "fix-", "-fix"])
def test_term_name_refuses_aliases(name):
    with pytest.raises(ValueError, match="slug"):
        cd.term_name(name)


@pytest.mark.parametrize("info, expected", [
    (None, "gone"),
    ({"status": {"state": "working"}}, "working"),
    ({"status": {"state": "idle"}}, "idle"),
    ({"records": {"x": {"state": "blocked"}}}, "blocked"),
    ({"status": {"state": "error"}}, "error"),
    ({"status": {"state": "done"}, "records": {"x": {"state": "blocked"}}}, "done"),
    ({}, "starting"),
])
def test_state(info, expected):
    assert cd.state(info) == expected


def _git(*args, cwd):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def test_project_root_main_and_worktree(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git("init", "-q", "-b", "main", cwd=repo)
    _git("-c", "user.email=a@b", "-c", "user.name=a", "commit", "-q", "--allow-empty", "-m", "x", cwd=repo)
    _git("worktree", "add", "-q", str(repo / ".wt" / "one"), "-b", "one", cwd=repo)
    assert cd.project_root(str(repo)) == str(repo.resolve())
    assert cd.project_root(str(repo / ".wt" / "one")) == str(repo.resolve())
    plain = tmp_path / "plain"
    plain.mkdir()
    assert cd.project_root(str(plain)) == str(plain.resolve())


# ---------------------------------------------------------------- settings


@pytest.fixture
def settings(tmp_path, monkeypatch):
    root = tmp_path / "work" / "app"
    root.mkdir(parents=True)
    monkeypatch.setattr(cd, "CONFIG", tmp_path / "config.json")
    monkeypatch.setattr(cd, "STATE", tmp_path / "state.json")
    monkeypatch.setattr(cd, "SETTINGS_DIR", tmp_path)
    monkeypatch.setenv("PI_CODING_AGENT_DIR", str(tmp_path / "pi-agent"))
    for key in ("ORBIT_PI_BOLT", "ORBIT_CLAUDE", "ORBIT_CODEX", "ORBIT_AGY", "HC_TERMINAL_ID",
                "HERDR_APP_HOME"):
        monkeypatch.delenv(key, raising=False)

    def write(config=None, state=None):
        if config is not None:
            cd.CONFIG.write_text(json.dumps(config))
        if state is not None:
            cd.STATE.write_text(json.dumps(state))

    return SimpleNamespace(write=write, root=str(root.resolve()), tmp=tmp_path)


def test_envify_expands_assignments(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("MYVAR", "yes")
    argv = cd._envify(["FOO=~", "BAR=$MYVAR", "mise", "run", "pi-bolt"])
    assert argv == ["env", f"FOO={tmp_path}", "BAR=yes", "mise", "run", "pi-bolt"]
    assert cd._envify(["pi-bolt", "--model", "x"]) == ["pi-bolt", "--model", "x"]


def test_base_command_precedence(settings, monkeypatch):
    root, tmp = settings.root, settings.tmp
    assert cd.base_command("pi-bolt", root) == ["pi-bolt"]
    settings.write(config={"pi-bolt": "global --a"})
    assert cd.base_command("pi-bolt", root) == ["global", "--a"]
    settings.write(config={
        "pi-bolt": "global --a",
        "rules": [{"prefix": str(tmp), "pi-bolt": "short --b"},
                  {"prefix": str(tmp / "work"), "pi-bolt": "long --c"},
                  {"prefix": str(tmp / "work"), "other": "x"}],
    })
    assert cd.base_command("pi-bolt", root) == ["long", "--c"]
    settings.write(config={"pi-bolt": "global --a", "projects": {root: {"pi-bolt": "project --d"}}})
    assert cd.base_command("pi-bolt", root) == ["project", "--d"]
    monkeypatch.setenv("ORBIT_PI_BOLT", "env --e")
    assert cd.base_command("pi-bolt", root) == ["env", "--e"]
    # Only Pi-Bolt exists; unknown keys fall back to the bare program.
    assert cd.base_command("claude", root) == ["pi-bolt"]


def test_resolve_spec_model_effort_precedence(settings):
    root = settings.root
    settings.write(config={}, state={"projects": {root: {"dev": {
        "model": "p/base", "effort": "low",
        "agents": {"pi-bolt": {"model": "p/agent", "effort": "medium"}}}}}})
    spec = cd.resolve_spec(root)
    assert (spec.engine, spec.model, spec.effort, spec.base) == ("pi-bolt", "p/agent", "medium", ["pi-bolt"])
    spec = cd.resolve_spec(root, model="p/flag", effort="high")
    assert (spec.engine, spec.model, spec.effort) == ("pi-bolt", "p/flag", "high")
    # dev.model/effort apply when no pi-bolt agent block overrides them.
    settings.write(state={"projects": {root: {"dev": {"model": "p/base", "effort": "low"}}}})
    spec = cd.resolve_spec(root)
    assert (spec.model, spec.effort) == ("p/base", "low")
    # Legacy state.json from v0.1.71 (dev.engine=codex) must not leak old model/effort onto pi-bolt.
    settings.write(state={"projects": {root: {
        "lead": {"engine": "claude", "model": "claude-opus-4-6", "effort": "high"},
        "dev": {"engine": "codex", "model": "gpt-5.4", "effort": "high",
                "agents": {"codex": {"model": "gpt-5.4", "effort": "high"}}},
    }}})
    legacy_spec = cd.resolve_spec(root)
    assert (legacy_spec.engine, legacy_spec.model, legacy_spec.effort) == ("pi-bolt", "", "")
    # Unless dev.agents.pi-bolt already has saved settings, which are still respected.
    settings.write(state={"projects": {root: {
        "dev": {"engine": "codex", "model": "gpt-5.4",
                "agents": {"codex": {"model": "gpt-5.4"}, "pi-bolt": {"model": "p/kept", "effort": "medium"}}},
    }}})
    kept_spec = cd.resolve_spec(root)
    assert (kept_spec.model, kept_spec.effort) == ("p/kept", "medium")
    # Root keys may use ~ or trailing slashes.
    settings.write(state={"projects": {root + "/": {"dev": {"model": "p/slash"}}}})
    assert cd.resolve_spec(root).model == "p/slash"
    with pytest.raises(cd.EngineMismatch, match="invalid --effort"):
        cd.resolve_spec(root, effort="turbo")
    with pytest.raises(cd.EngineMismatch, match="not allowed"):
        cd.resolve_spec(root, engine="claude")
    with pytest.raises(cd.EngineMismatch, match="not allowed"):
        cd.resolve_spec(root, engine="codex")


def test_devsettings_command_and_list_engines(settings, monkeypatch):
    root = settings.root
    settings.write(config={"projects": {root: {"pi-bolt": "mise run pi-bolt"}}}, state={})
    monkeypatch.setattr(cd.shutil, "which", lambda prog, path=None: "/bin/" + prog)
    ds = cd.DevSettings(root)
    argv, installed = ds.command("pi-bolt", root)
    assert argv == ["mise", "run", "pi-bolt"] and installed is True
    with pytest.raises(ValueError):
        ds.command("claude", root)
    rows = cd.list_engines(root)
    assert rows == [{
        "key": "pi-bolt", "name": "Pi-Bolt", "installed": True, "allowed": True,
        "default": True, "support": "full", "command": ["mise", "run", "pi-bolt"],
        "settings": {"model": "", "effort": "", "command": "mise run pi-bolt"},
    }]


def test_build_argv_flags_and_overrides():
    base = ["pi-bolt", "--herdr-pi", "--tui-mode", "fullscreen", "--model", "old", "--thinking", "low",
            "--session", "old", "--no-mcp"]
    spec = cd.DevSpec(engine="pi-bolt", model="p/new", effort="high", base=base)
    sid = str(uuid.uuid4())
    argv = cd.build_argv(spec, session_id=sid, append_prompt="Lead instructions")
    assert argv.count("--herdr-pi") == 1 and argv.count("--no-mcp") == 1
    assert argv.count("--tui-mode") == 1 and argv[argv.index("--tui-mode") + 1] == "fullscreen"
    assert "--no-skills" not in argv and "--no-approve" not in argv
    assert argv[argv.index("--model") + 1] == "p/new" and "old" not in argv
    assert argv[argv.index("--thinking") + 1] == "high"
    assert "--session" not in argv and argv[argv.index("--session-id") + 1] == sid
    assert argv[argv.index("--append-system-prompt") + 1] == "Lead instructions"
    # Resume uses --session, never --session-id.
    resumed = cd.build_argv(spec, session="abc")
    assert "--session-id" not in resumed and resumed[resumed.index("--session") + 1] == "abc"
    # Bare launch adds only --herdr-pi (and session id); Pi's settings.json controls everything else.
    bare = cd.build_argv(cd.DevSpec(base=["pi-bolt"]), session_id="s1")
    assert "--model" not in bare and "--thinking" not in bare
    assert bare == ["pi-bolt", "--herdr-pi", "--session-id", "s1"]
    # Dev run_args includes the non-interactive worker append prompt.
    run = cd.run_args("task", "/wt", cd.DevSpec(base=["pi-bolt"]), "Fix", "/repo")
    assert "--append-system-prompt" in run
    assert "ask_user_question" in run[run.index("--append-system-prompt") + 1]


def test_lead_prompt_is_minimal_and_separate():
    path = cd.lead_prompt_path()
    assert path.name == "lead-prompt.md" and path.is_file()
    text = cd.lead_prompt_text()
    assert "Orbit lead" in text and "{{LEAD_MD}}" in text
    assert "orbit-dev" in text


def test_labels_redaction_and_preview(settings, monkeypatch):
    spec = cd.DevSpec(engine="pi-bolt", base=["pi-bolt"])
    labels = cd.labels_for(spec, "Fix login", settings.root)
    assert "--label" in labels and "orbit.role=dev" in labels
    assert "orbit.engine=pi-bolt" in labels and "orbit.task=Fix login" in labels
    assert not any(x.startswith("orbit.lead=") for x in labels)
    monkeypatch.setenv("HC_TERMINAL_ID", "lead1")
    assert "orbit.lead=lead1" in cd.labels_for(spec, "x", settings.root)
    args = ["run", "--", "env", "API_KEY=secret", "pi-bolt", "--token", "abc", "--model", "m"]
    assert cd.redacted(args) == ["run", "--", "env", "API_KEY=<redacted>", "pi-bolt",
                                 "--token", "<redacted>", "--model", "m"]
    preview = cd.preview(args)
    assert "API_KEY=<redacted>" in preview and "secret" not in preview and "abc" not in preview


def test_run_args_launches_pi_bolt_with_session_and_labels(settings, monkeypatch):
    root = settings.root
    spec = cd.resolve_spec(root, model="p/m", effort="high")
    args = cd.run_args("fix-login", root, spec, "Fix login", root, number=2)
    assert args[:4] == ["run", "--bg", "--no-parent", "--name"]
    assert args[4] == "dr-fix-login"
    assert "--cwd" in args and args[args.index("--cwd") + 1] == root
    assert "orbit.slug=fix-login" in args and "orbit.number=2" in args
    sep = args.index("--")
    launch = args[sep + 1:]
    assert launch[0] == sys.executable and launch[1].endswith("orbit-dev")
    assert launch[2:4] == ["_feed", "pi-bolt"]
    argv = launch[4:]
    assert argv[0] == "pi-bolt" and "--model" in argv and argv[argv.index("--model") + 1] == "p/m"
    assert argv[argv.index("--thinking") + 1] == "high"
    sid = argv[argv.index("--session-id") + 1]
    uuid.UUID(sid)
    assert argv[argv.index("--append-system-prompt") + 1] == cd.DEV_APPEND_PROMPT
    # Lead launches include the minimal appended prompt with placeholders expanded.
    lead = cd.run_args("lead", root, spec, "Lead", root, lead=True)
    lead_argv = lead[lead.index("--") + 1 + 4:]
    lead_prompt = lead_argv[lead_argv.index("--append-system-prompt") + 1]
    assert lead_prompt == cd.lead_prompt_text(root)
    assert root in lead_prompt and "{{PROJECT}}" not in lead_prompt and "{{LEAD_MD}}" not in lead_prompt
    # A custom program gets a wrapper label and keeps argv literal.
    custom = cd.DevSpec(engine="pi-bolt", model="p/m", base=["env", "FOO=1", "my-pi"])
    custom_args = cd.run_args("x", root, custom, "X", root)
    assert "orbit.wrapper=model:my-pi" in custom_args
    tail = custom_args[custom_args.index("--") + 1 + 4:]
    assert tail[:3] == ["env", "FOO=1", "my-pi"]
    # Fresh session IDs differ, but the stable launch identity is the same.
    again = cd.run_args("fix-login", root, spec, "Fix login", root, number=2)
    id1 = next(a for a in args if a.startswith("orbit.launch="))
    id2 = next(a for a in again if a.startswith("orbit.launch="))
    assert id1 == id2
    assert args[args.index("--") + 1 + 4:][args[args.index("--") + 1 + 4:].index("--session-id") + 1] != \
        again[again.index("--") + 1 + 4:][again[again.index("--") + 1 + 4:].index("--session-id") + 1]


def test_integration_and_decisions(settings):
    root = settings.root
    assert cd.integration(root) == ("ask", "default")
    settings.write(state={"projects": {root: {"lead": {"integration": "auto"}}}})
    assert cd.integration(root) == ("push", "project")
    effective, source, level = cd.decision_policy(root)
    assert source == "default" and level == "push"
    assert effective["product"] is True and effective["repo_changes"] is True
    assert effective["secrets"] is False
    settings.write(state={"projects": {root: {"lead": {
        "integration": "merge", "decisions": {"product": False, "secrets": True}}}}})
    effective, source, level = cd.decision_policy(root)
    assert source == "project" and level == "merge"
    assert effective["product"] is False and effective["secrets"] is True
    assert effective["repo_changes"] is False
    settings.write(state={"projects": {root: {"lead": {"integration": "bogus"}}}})
    assert cd.integration(root) == ("ask", "project")


def test_sawtooth_memory_paths_env_and_disable(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    agent = tmp_path / "agent"
    custom = tmp_path / "custom-saw"
    slug = f"repo-{cd._fnv1a_8(str(root))}"
    m1 = custom / "memories" / slug / "20261228-010000-0001.md"
    m2 = custom / "memories" / slug / "20261228-020000-0002.md"
    m1.parent.mkdir(parents=True)
    m1.write_text("older\n")
    m2.write_text("newer\n")
    monkeypatch.setenv("PI_SAWTOOTH_MEMORY_DIR", str(custom))
    monkeypatch.delenv("PI_SAWTOOTH_MEMORY_DISABLE", raising=False)
    assert cd.sawtooth_memory_paths(root, agent) == [root / ".pi/LEDGER.md", m2, m1]
    monkeypatch.setenv("PI_SAWTOOTH_MEMORY_DISABLE", "1")
    assert cd.sawtooth_memory_paths(root, agent) == [root / ".pi/LEDGER.md"]

def test_context_paths_and_files(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    agent = tmp_path / "agent"
    agent.mkdir()
    monkeypatch.setenv("PI_CODING_AGENT_DIR", str(agent))
    settings = cd.DevSettings(str(root))
    paths, truncated = cd.instruction_paths(root, settings)
    assert paths == [agent / "AGENTS.md", root / "AGENTS.md", root / "CLAUDE.md"]
    assert truncated is False
    settings.cfg = {"shared_instructions": ["a.md", "b.md"]}
    assert cd.instruction_paths(root, settings) == ([root / "a.md", root / "b.md"], False)
    settings.cfg = {"shared_instructions": [f"f{i}.md" for i in range(14)]}
    paths, truncated = cd.instruction_paths(root, settings)
    assert len(paths) == cd.INSTRUCTION_LIMIT and truncated is True
    settings.cfg = {"shared_instructions": "bad"}
    with pytest.raises(ValueError):
        cd.instruction_paths(root, settings)
    assert cd.context_file(root / "missing.md") is None
    (root / "AGENTS.md").write_text("project rules\n")
    part = cd.context_file(root / "AGENTS.md")
    assert part["text"] == "project rules\n" and part["truncated"] is False
    (root / "big.md").write_text("x" * (cd.CONTEXT_BYTES + 10))
    big = cd.context_file(root / "big.md")
    assert big["truncated"] is True and len(big["text"]) == cd.CONTEXT_BYTES
    (root / "link.md").symlink_to(root / "AGENTS.md")
    assert "error" in cd.context_file(root / "link.md")


def test_lead_context_and_print(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    agent = tmp_path / "agent"
    agent.mkdir()
    monkeypatch.setenv("PI_CODING_AGENT_DIR", str(agent))
    slug = f"repo-{cd._fnv1a_8(str(root))}"
    mem = agent / "memory/memories" / slug / "20261228-120000-abcd.md"
    mem.parent.mkdir(parents=True)
    mem.write_text("sawtooth fact\n")
    ledger = root / ".pi/LEDGER.md"
    ledger.parent.mkdir()
    ledger.write_text("team ledger\n")
    (root / "AGENTS.md").write_text("root instructions\n")
    monkeypatch.setattr(cd, "ticket_api", lambda: SimpleNamespace(
        Folder=SimpleNamespace(metadata=lambda path, create=False: None)))
    data = cd.lead_context(root, cd.DevSettings(str(root)), "pi-bolt")
    assert data["state"] is None and data["memory"] is None
    assert [p["text"] for p in data["pi_memory"]] == ["team ledger\n", "sawtooth fact\n"]
    assert [p["path"] for p in data["instructions"]] == [str(root / "AGENTS.md")]
    assert "pi-sawtooth" in data["reminder"] and "learned.md" in data["reminder"]
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        cd.print_context(data)
    text = buf.getvalue()
    assert "## Pi-Sawtooth memory" in text and "sawtooth fact" in text and "team ledger" in text
    assert "## Project instructions" in text and "root instructions" in text


def test_context_engine_only_pi_bolt(settings):
    ds = cd.DevSettings(settings.root)
    assert cd.context_engine(SimpleNamespace(engine=None), ds, None) == "pi-bolt"
    assert cd.context_engine(SimpleNamespace(engine="pi-bolt"), ds, None) == "pi-bolt"
    with pytest.raises(ValueError):
        cd.context_engine(SimpleNamespace(engine="claude"), ds, None)


def test_installed_playbook_and_lead_status(tmp_path):
    data = tmp_path / "herdr/data/orbit"
    mod = tmp_path / "herdr/mods/orbit"
    (mod / "lead").mkdir(parents=True)
    (mod / "lead/LEAD.md").write_text("playbook\n")
    data.mkdir(parents=True)
    (data / "install.json").write_text(json.dumps({"version": "1.2.3", "mode": "copy"}))
    installed = cd.installed_playbook(data)
    assert installed["version"] == "1.2.3" and installed["linked"] is False
    assert installed["path"] == str(mod / "lead/LEAD.md")
    status = cd.lead_status("t1", {"playbook": installed["playbook"], "version": "1.2.3",
                                   "acked_at": 10}, installed)
    assert status["known"] is True and status["current"] is True and status["acked_at"] == 10
    stale = cd.lead_status("t1", {"playbook": "old", "version": "1.0"}, installed)
    assert stale["current"] is False and stale["current_version"] == "1.2.3"
    assert cd.version_label(None) == "unknown" and cd.version_label("1.2.3") == "v1.2.3"


def test_enabled_models_allowlist_validates_cli_model(settings, monkeypatch):
    agent = settings.tmp / "pi-agent"
    agent.mkdir(parents=True, exist_ok=True)
    (agent / "settings.json").write_text(json.dumps({
        "enabledModels": ["google/gemini-helium", "alibaba-maas/deepseek-v4.1-flash-1214"],
    }))
    # Settings-configured default still passes when --model is omitted.
    settings.write(state={"projects": {settings.root: {
        "dev": {"engine": "pi-bolt", "agents": {"pi-bolt": {"model": "custom/saved-model"}}},
    }}})
    assert cd.resolve_spec(settings.root).model == "custom/saved-model"
    # Exact enabledModel passes; unique bare suffix resolves to canonical provider/model.
    assert cd.resolve_spec(settings.root, model="google/gemini-helium").model == "google/gemini-helium"
    assert cd.resolve_spec(settings.root, model="deepseek-v4.1-flash-1214").model == "alibaba-maas/deepseek-v4.1-flash-1214"
    # Disallowed CLI --model fails with EngineMismatch (exit 2).
    with pytest.raises(cd.EngineMismatch, match="enabledModels"):
        cd.resolve_spec(settings.root, model="openai/gpt-5")
    # Empty enabledModels falls back to allowing any model string.
    (agent / "settings.json").write_text(json.dumps({"enabledModels": []}))
    assert cd.resolve_spec(settings.root, model="openai/gpt-5").model == "openai/gpt-5"

def _auto_catalog(settings, monkeypatch, enabled, costs, devs=(), usage=None):
    """enabledModels + per-model costs + faked dev load + a private usage cache."""
    agent = settings.tmp / "pi-agent"
    agent.mkdir(parents=True, exist_ok=True)
    (agent / "settings.json").write_text(json.dumps({"enabledModels": enabled}))
    store = {}
    for fid, (inp, out) in costs.items():
        provider, mid = fid.split("/", 1)
        store.setdefault(provider, {"models": []})["models"].append(
            {"id": mid, "cost": {"input": inp, "output": out}})
    (agent / "models-store.json").write_text(json.dumps(store))
    monkeypatch.setenv("XDG_CACHE_HOME", str(settings.tmp / "cache"))
    path = settings.tmp / "cache" / "orbit" / "dev-model-usage.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(usage or {}))
    monkeypatch.setattr(cd, "list_devs", lambda root=None: list(devs))


_AUTO_COSTS = {"p/cheap": (0.3, 1.2), "p/mid": (1.4, 4.4), "q/mid": (1.5, 4.5), "r/top": (4, 20)}
_AUTO_ENABLED = list(_AUTO_COSTS)


def test_auto_model_spreads_by_load_then_lru(settings, monkeypatch):
    devs = [{"labels": {"orbit.model": "p/mid"}}, {"labels": {"orbit.model": "p/mid"}}]
    _auto_catalog(settings, monkeypatch, _AUTO_ENABLED, _AUTO_COSTS, devs=devs)
    assert cd.resolve_spec(settings.root, tier="mid").model == "q/mid"  # least-loaded model
    devs = [{"labels": {"orbit.model": "p/mid"}}, {"labels": {"orbit.model": "q/mid"}},
            {"labels": {"orbit.model": "p/cheap"}}]
    _auto_catalog(settings, monkeypatch, _AUTO_ENABLED, _AUTO_COSTS, devs=devs)
    assert cd.resolve_spec(settings.root, tier="mid").model == "q/mid"  # tie -> least-loaded provider
    _auto_catalog(settings, monkeypatch, _AUTO_ENABLED, _AUTO_COSTS, usage={"p/mid": 2000, "q/mid": 1000})
    assert cd.resolve_spec(settings.root, tier="mid").model == "q/mid"  # tie -> least recently used
    _auto_catalog(settings, monkeypatch, _AUTO_ENABLED, _AUTO_COSTS)
    assert cd.resolve_spec(settings.root, tier="mid").model == "p/mid"  # tie -> id
    assert cd.resolve_spec(settings.root, tier="low").model == "p/cheap"
    assert cd.resolve_spec(settings.root, tier="high").model == "r/top"
    assert cd.resolve_spec(settings.root, tier="mid").auto_tier == "mid"


def test_tier_flag_and_auto_setting_precedence(settings, monkeypatch):
    _auto_catalog(settings, monkeypatch, _AUTO_ENABLED, _AUTO_COSTS)
    settings.write(state={"projects": {settings.root: {
        "dev": {"engine": "pi-bolt", "agents": {"pi-bolt": {"model": "auto"}}},
    }}})
    assert cd.resolve_spec(settings.root).model == "p/mid"  # settings 'auto' routes to the mid tier
    assert cd.resolve_spec(settings.root, tier="low").model == "p/cheap"
    explicit = cd.resolve_spec(settings.root, model="r/top", tier="low")
    assert explicit.model == "r/top" and explicit.auto_tier == ""  # explicit --model wins
    with pytest.raises(cd.EngineMismatch, match="tier"):
        cd.resolve_spec(settings.root, tier="bogus")
    (settings.tmp / "pi-agent" / "settings.json").write_text(json.dumps({"enabledModels": []}))
    with pytest.raises(cd.EngineMismatch, match="enabledModels"):
        cd.resolve_spec(settings.root, tier="mid")


def test_auto_model_requires_costs_and_tier_pool(settings, monkeypatch):
    _auto_catalog(settings, monkeypatch, ["p/mid"], {})  # no cost metadata -> no tier
    with pytest.raises(cd.EngineMismatch, match="tier"):
        cd.resolve_spec(settings.root, tier="mid")


def test_labels_record_model_and_usage_tracks_lru(settings, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(settings.tmp / "cache"))
    spec = cd.DevSpec(engine="pi-bolt", base=["pi-bolt"], model="p/mid")
    labels = dict(p.split("=", 1) for p in cd.labels_for(spec, "Task", settings.root) if "=" in p)
    assert labels["orbit.model"] == "p/mid"
    plain = cd.DevSpec(engine="pi-bolt", base=["pi-bolt"])
    assert "orbit.model" not in dict(p.split("=", 1) for p in cd.labels_for(plain, "Task", settings.root) if "=" in p)
    cd._record_model_use("p/mid")
    cd._record_model_use("q/mid")
    usage = json.loads((settings.tmp / "cache" / "orbit" / "dev-model-usage.json").read_text())
    assert set(usage) == {"p/mid", "q/mid"} and usage["p/mid"] > 0


def test_tier_flag_parses_and_rejects_unknown():
    args = cd.parser().parse_args(["start", "fix", "--cwd", "/w", "--tier", "low"])
    assert args.tier == "low"
    with pytest.raises(SystemExit):
        cd.parser().parse_args(["start", "fix", "--cwd", "/w", "--tier", "bogus"])

