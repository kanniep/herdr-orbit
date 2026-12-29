"""Tests of bin/orbit-status with Pi-Bolt session JSONL and model catalogs."""
import importlib.machinery
import importlib.util
import json
import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

BIN = Path(__file__).resolve().parent.parent / "mods" / "orbit" / "bin"


def _load(name, file):
    loader = importlib.machinery.SourceFileLoader(name, str(BIN / file))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


cs = _load("orbit_status", "orbit-status")
NOW_MS = int(time.time() * 1000)


def _jsonl(path: Path, entries) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(e, separators=(",", ":")) + "\n" for e in entries), encoding="utf-8")
    return path


def _session(agent: Path, cwd: str, name="2026-12-17T08-00-00-000Z_abc.jsonl"):
    folder = agent / "sessions" / cs.encode_cwd(cwd)
    folder.mkdir(parents=True, exist_ok=True)
    return folder / name


def _message(provider="openai", model="gpt-5", inp=100, out=20, read=50, write=10, total=180,
             cost=0.012, effort="high", ts=NOW_MS):
    return {"type": "message", "timestamp": "2026-12-17T08:00:00Z", "message": {
        "role": "assistant", "provider": provider, "model": model, "thinkingLevel": effort,
        "timestamp": ts, "usage": {"input": inp, "output": out, "cacheRead": read, "cacheWrite": write,
                                   "totalTokens": total, "cost": {"total": cost}}}}


@pytest.fixture
def env(tmp_path, monkeypatch):
    agent = tmp_path / "agent"
    agent.mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PI_CODING_AGENT_DIR", str(agent))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.delenv("PI_CODING_AGENT_SESSION_DIR", raising=False)
    monkeypatch.delenv("ORBIT_PI_BOLT", raising=False)
    monkeypatch.delenv("HERDR_APP_HOME", raising=False)
    monkeypatch.setattr(cs, "SETTINGS_DIR", tmp_path / "herdr/data/orbit")
    return SimpleNamespace(agent=agent, tmp=tmp_path, cache=tmp_path / "cache")


def test_encode_cwd():
    assert cs.encode_cwd("/work/app") == "--work-app--"
    assert cs.encode_cwd("/a/b:c") == "--a-b-c--"
    assert cs.encode_cwd("/") == "----"


def test_parse_session_file_and_incremental_cache(env):
    path = _jsonl(env.agent / "s.jsonl", [
        {"type": "session", "id": "abc", "cwd": "/work/app", "timestamp": "2026-12-17T08:00:00Z"},
        {"type": "model_change", "provider": "openai", "modelId": "gpt-5"},
        {"type": "thinking_level_change", "thinkingLevel": "medium"},
        _message(inp=100, out=20, read=50, write=10, total=180, cost=0.012, effort="high"),
    ])
    first = cs._parse_session_file(path, None)
    assert first["session_id"] == "abc" and first["cwd"] == "/work/app"
    assert first["provider"] == "openai" and first["model_id"] == "gpt-5"
    assert first["model"] == "openai/gpt-5" and first["effort"] == "high"
    assert first["context_used"] == 160
    assert first["tokens_input"] == 100 and first["tokens_output"] == 20
    assert first["tokens_cached"] == 50 and first["tokens_total"] == 180
    assert first["cost_usd"] == pytest.approx(0.012)
    assert first["updated_at"] == int(NOW_MS / 1000)
    assert first["offset"] == path.stat().st_size
    # Incremental read only consumes complete appended lines.
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(_message(inp=5, out=2, read=0, write=0, total=7, cost=0.003)) + "\n")
    second = cs._parse_session_file(path, first)
    assert second["tokens_input"] == 105 and second["tokens_output"] == 22
    assert second["tokens_total"] == 187 and second["cost_usd"] == pytest.approx(0.015)
    assert second["context_used"] == 5
    assert second["offset"] == path.stat().st_size
    # Partial line is ignored until finished.
    before = path.stat().st_size
    with path.open("a", encoding="utf-8") as f:
        f.write('{"type":"message"')
    third = cs._parse_session_file(path, second)
    assert third["offset"] == before and third["tokens_total"] == 187


def _store(agent: Path):
    data = {"openai": {"models": [
        {"id": "gpt-5", "name": "GPT-5", "contextWindow": 400000, "reasoning": True},
        {"id": "gpt-mini", "name": "GPT-5 mini", "contextWindow": 200000, "reasoning": False},
    ]}}
    (agent / "models-store.json").write_text(json.dumps(data))


def test_status_of_reads_pi_session(env, monkeypatch):
    _store(env.agent)
    path = _session(env.agent, "/work/app")
    _jsonl(path, [
        {"type": "session", "id": "abc", "cwd": "/work/app", "timestamp": "2026-12-17T08:00:00Z"},
        _message(),
    ])
    info = {"cwd": "/work/app", "created_ms": NOW_MS, "pid": 100, "labels": {},
            "status": {"app": "pi", "state": "working"},
            "foreground": {"argv": ["pi-bolt", "--session-id", "abc", "--model", "openai/gpt-5"], "pid": 100,
                           "cwd": "/work/app"}}
    monkeypatch.setattr(cs, "_hc_get", lambda addr: info if addr == "t1" else None)
    monkeypatch.setattr(cs, "_pi_process", lambda pid, argv: (pid, argv) if argv else (None, None))
    monkeypatch.setattr(cs, "_proc_environ", lambda pid: {"PI_CODING_AGENT_DIR": str(env.agent)})
    monkeypatch.setattr(cs, "_place_of", lambda cwd: {"cwd": cwd, "repo_name": "app"})
    cache = {}
    out = cs.status_of("t1", cache)
    assert out["engine"] == "pi-bolt"
    assert out["session_id"] == "abc"
    assert out["model"] == "openai/gpt-5" and out["model_label"] == "GPT-5"
    assert out["effort"] == "high"
    assert out["context"] == {"used": 160, "window": 400000, "percent": 0.0}
    assert out["tokens"] == {"input": 100, "output": 20, "cached": 50, "total": 180}
    assert out["cost_usd"] == pytest.approx(0.012)
    assert out["state"] == "working" and out["place"] == {"cwd": "/work/app", "repo_name": "app"}
    assert str(path) in cache
    assert "permission_mode" not in out and "account" not in out and "limits" not in out


def test_status_of_model_from_argv_without_session(env, monkeypatch):
    _store(env.agent)
    info = {"cwd": "/work/app", "created_ms": NOW_MS, "pid": 100, "status": {"app": "pi-bolt", "state": "idle"},
            "foreground": {"argv": ["pi-bolt", "--model", "openai/gpt-mini", "--thinking", "low"],
                           "pid": 100, "cwd": "/work/app"}}
    monkeypatch.setattr(cs, "_hc_get", lambda addr: info)
    monkeypatch.setattr(cs, "_pi_process", lambda pid, argv: (pid, argv))
    monkeypatch.setattr(cs, "_proc_environ", lambda pid: {})
    monkeypatch.setattr(cs, "_place_of", lambda cwd: None)
    out = cs.status_of("t1", {})
    assert out["model"] == "openai/gpt-mini" and out["model_label"] == "GPT-5 mini"
    assert out["effort"] == "low" and out["context"] is None
    assert out["session_id"] is None


def test_status_of_ignores_other_apps_and_reports_dropped_args(env, monkeypatch):
    info = {"status": {"app": "bash", "state": "working"}, "foreground": {"argv": ["bash"], "pid": 1}}
    monkeypatch.setattr(cs, "_hc_get", lambda addr: info)
    monkeypatch.setattr(cs, "_pi_process", lambda pid, argv: (None, None))
    assert cs.status_of("t1", {})["engine"] is None
    env_dir = env.tmp / "herdr/data/orbit"
    env_dir.mkdir(parents=True)
    (env_dir / "leads.json").write_text(json.dumps({"t1": {
        "started_at": NOW_MS, "engine": "pi-bolt", "launcher_pid": 1,
        "wrapper": "resume:mise run lead"}}))
    argv = ["pi-bolt", "--herdr-pi"]
    assert cs._lead_dropped_args("t1", argv) == "mise run lead"
    assert cs._lead_dropped_args("t1", ["pi-bolt", "--session", "abc"]) is None
    (env_dir / "leads.json").write_text(json.dumps({"t1": {"wrapper": "system:lead.sh", "ended_at": NOW_MS}}))
    assert cs._lead_dropped_args("t1", argv) is None


def test_defaults_settings_and_last_session(env):
    _store(env.agent)
    (env.agent / "settings.json").write_text(json.dumps({
        "defaultProvider": "openai", "defaultModel": "gpt-5", "defaultThinkingLevel": "medium",
        "modelThinkingLevels": {"openai/gpt-5": "high"}}))
    data = cs.defaults_of()
    assert data["engine"] == "pi-bolt" and data["model"] == "openai/gpt-5"
    assert data["model_label"] == "GPT-5" and data["effort"] == "high"
    assert data["source"] == {"model": "config", "effort": "config"}
    assert "account" not in data
    (env.agent / "settings.json").unlink()
    _jsonl(_session(env.agent, "/old"), [
        {"type": "session", "id": "old", "cwd": "/old"},
        _message(provider="openai", model="gpt-mini", effort="low"),
    ])
    fallback = cs.defaults_of()
    assert fallback["model"] == "openai/gpt-mini" and fallback["effort"] == "low"
    assert fallback["source"] == {"model": "last_session", "effort": "last_session"}


def test_model_choices_uses_enabled_models_and_list_models_cache(env, monkeypatch):
    _store(env.agent)
    (env.agent / "settings.json").write_text(json.dumps({"enabledModels": ["openai/gpt-mini"]}))
    calls = []

    def fake_run(argv, **kwargs):
        calls.append(argv)
        return SimpleNamespace(returncode=0, stdout=(
            "provider model window context maxoutput thinking\n"
            "openai gpt-5 400k text yes\n"
            "anthropic claude-x 200k text no\n"))

    monkeypatch.setattr(cs.subprocess, "run", fake_run)
    choices = cs.model_choices()
    assert choices[0] == {"id": "openai/gpt-mini", "label": "GPT-5 mini"}
    assert any(c["id"] == "anthropic/claude-x" for c in choices)
    assert calls == [["pi-bolt", "--list-models"]]
    # Cached for the day: a second call does not invoke pi-bolt.
    assert cs.model_choices() == choices
    assert len(calls) == 1
    details = cs.model_choices(details=True)
    assert calls[-1] == ["hc", "ls", "--json"]  # details also probes Herdr for active dev counts
    assert "provider_active" not in details  # the fake hc stdout is not terminal JSON
    assert details["source"] == "pi-bolt"
    assert details["effort_fallback"] is False
    assert "off" in details["efforts"] and "max" in details["efforts"]
    mini = next(m for m in details["models"] if m["id"] == "openai/gpt-mini")
    assert mini["efforts"] == []
    full = next(m for m in details["models"] if m["id"] == "openai/gpt-5")
    assert full["efforts"] == list(cs.THINKING_LEVELS)


def test_parse_session_file_resets_on_truncation(env):
    path = _jsonl(env.agent / "trunc.jsonl", [
        {"type": "session", "id": "t1", "cwd": "/work/app"},
        _message(inp=100, out=20, read=0, write=0, total=120, cost=0.01),
        _message(inp=200, out=40, read=0, write=0, total=240, cost=0.02),
    ])
    first = cs._parse_session_file(path, None)
    assert first["tokens_total"] == 360 and first["cost_usd"] == pytest.approx(0.03)
    # Truncate/rewrite the file to a smaller size: totals must reset, not double-count.
    with path.open("w", encoding="utf-8") as f:
        f.write(json.dumps({"type": "session", "id": "t1", "cwd": "/work/app"}) + "\n")
        f.write(json.dumps(_message(inp=10, out=5, read=0, write=0, total=15, cost=0.001)) + "\n")
    second = cs._parse_session_file(path, first)
    assert second["tokens_total"] == 15 and second["cost_usd"] == pytest.approx(0.001)


def test_dropped_args_lead_playbook_and_dev_wrapper(env):
    env_dir = env.tmp / "herdr/data/orbit"
    env_dir.mkdir(parents=True)
    (env_dir / "leads.json").write_text(json.dumps({
        "t1": {"started_at": NOW_MS, "wrapper": "playbook:mise run lead"},
        "t2": {"started_at": NOW_MS, "wrapper": "argument:wrapper.sh"},
    }))
    argv = ["pi-bolt", "--herdr-pi"]
    assert cs._lead_dropped_args("t1", argv) == "mise run lead"
    assert cs._lead_dropped_args("t2", argv) == "wrapper.sh"
    assert cs._lead_dropped_args("t1", ["pi-bolt", "--append-system-prompt", "hi"]) is None
    # Dev terminal wrapper label triggers when --model or --thinking was dropped.
    assert cs._lead_dropped_args("d1", argv, {"orbit.wrapper": "model:my-pi"}) == "my-pi"
    assert cs._lead_dropped_args("d1", ["pi-bolt", "--model", "p/m"], {"orbit.wrapper": "model:my-pi"}) is None
    assert cs._lead_dropped_args("d1", argv, {"orbit.wrapper": "effort:my-pi"}) == "my-pi"
    assert cs._lead_dropped_args("d1", ["pi-bolt", "--thinking", "high"], {"orbit.wrapper": "effort:my-pi"}) is None


def test_status_of_app_pi_without_proc_argv_and_session_dir_env(env, monkeypatch):
    _store(env.agent)
    custom_sessions = env.tmp / "custom-sessions"
    monkeypatch.setenv("PI_CODING_AGENT_SESSION_DIR", str(custom_sessions))
    path = custom_sessions / cs.encode_cwd("/work/app") / "2026-12-17T08-00-00Z_abc.jsonl"
    _jsonl(path, [
        {"type": "session", "id": "abc", "cwd": "/work/app"},
        _message(),
    ])
    info = {"cwd": "/work/app", "created_ms": NOW_MS, "pid": 100, "labels": {},
            "status": {"app": "pi", "state": "idle"}, "foreground": {"pid": 100, "cwd": "/work/app"}}
    monkeypatch.setattr(cs, "_hc_get", lambda addr: info)
    monkeypatch.setattr(cs, "_pi_process", lambda pid, argv: (None, None))
    monkeypatch.setattr(cs, "_place_of", lambda cwd: None)
    out = cs.status_of("t1", {})
    assert out["engine"] == "pi-bolt" and out["session_id"] == "abc"
    assert out["model"] == "openai/gpt-5" and out["state"] == "idle"
    assert out["dropped_args"] is None


def test_list_models_splits_multiword_orbit_pi_bolt(env, monkeypatch):
    monkeypatch.setenv("ORBIT_PI_BOLT", "env FOO=1 pi-bolt --flag")
    seen = []

    def fake_run(argv, **kwargs):
        seen.append(argv)
        return SimpleNamespace(returncode=0, stdout="provider model ctx max think\np m 100k 16k yes\n")

    monkeypatch.setattr(cs.subprocess, "run", fake_run)
    rows = cs._list_models(refresh=True)
    assert seen == [["env", "FOO=1", "pi-bolt", "--flag", "--list-models"]]
    assert rows and rows[0]["id"] == "p/m"


def test_main_prints_json(env, monkeypatch):
    import contextlib
    import io
    monkeypatch.setattr(cs, "status_of", lambda addr, cache: {"engine": "pi-bolt", "addr": addr})
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        assert cs.main(["t1", "t2"]) == 0
    data = json.loads(buf.getvalue())
    assert data["t1"]["addr"] == "t1" and data["t2"]["addr"] == "t2"
    assert cs.main(["--bad"]) == 2


def test_active_dev_counts_reads_orbit_model_labels(env, monkeypatch):
    terms = {"terminals": [{"name": "dr-a", "address": "t1"}, {"name": "dr-b", "address": "t2"},
                           {"name": "dr-c", "address": "t3"}, {"name": "shell", "address": "t4"}]}
    monkeypatch.setattr(cs.subprocess, "run",
                        lambda argv, **kw: SimpleNamespace(returncode=0, stdout=json.dumps(terms)))
    infos = {"t1": {"labels": {"orbit.role": "dev", "orbit.model": "p/m"}},
             "t2": {"labels": {"orbit.role": "dev", "orbit.model": "p/m"}},
             "t3": {"labels": {"orbit.role": "dev"}}}  # older dev without a model label
    monkeypatch.setattr(cs, "_hc_get", lambda addr: infos.get(addr))
    assert cs._active_dev_counts() == ({"p/m": 2}, {"p": 2})
    monkeypatch.setattr(cs.subprocess, "run", lambda argv, **kw: SimpleNamespace(returncode=1, stdout=""))
    assert cs._active_dev_counts() is None


def test_model_choices_tiers_cost_sort_and_active_devs(env, monkeypatch):
    (env.agent / "models-store.json").write_text(json.dumps({
        "google": {"models": [{"id": "gemini-carbon", "name": "Gemini Carbon", "reasoning": True,
                               "cost": {"input": 4, "output": 20}}]},
        "hwc-maas": {"models": [{"id": "glm", "name": "GLM", "reasoning": True,
                                 "cost": {"input": 1.4, "output": 4.4}}]},
        "alibaba-maas": {"models": [{"id": "deepseek-flash", "name": "DeepSeek Flash", "reasoning": True,
                                     "cost": {"input": 0.3, "output": 1.2}}]},
    }))
    enabled = ["google/gemini-carbon", "hwc-maas/glm", "alibaba-maas/deepseek-flash"]
    (env.agent / "settings.json").write_text(json.dumps({"enabledModels": enabled}))
    monkeypatch.setattr(cs, "_list_models", lambda *a, **k: [])
    monkeypatch.setattr(cs, "_active_dev_counts",
                        lambda: ({"alibaba-maas/deepseek-flash": 2}, {"alibaba-maas": 2}))
    details = cs.model_choices(details=True, enabled_only=True)
    assert [m["id"] for m in details["models"]] == [
        "alibaba-maas/deepseek-flash", "hwc-maas/glm", "google/gemini-carbon"]  # cheapest first
    assert {m["id"]: m["tier"] for m in details["models"]} == {
        "alibaba-maas/deepseek-flash": "low", "hwc-maas/glm": "mid", "google/gemini-carbon": "high"}
    assert {m["id"]: m["cost_blended"] for m in details["models"]} == {
        "alibaba-maas/deepseek-flash": 0.75, "hwc-maas/glm": 2.9, "google/gemini-carbon": 12.0}
    assert details["models"][0]["active_devs"] == 2
    assert details["models"][1]["active_devs"] == 0
    assert details["provider_active"] == {"alibaba-maas": 2}
    assert details["enabled_models"] == enabled  # raw settings order preserved
    # Herdr unreachable: counts are omitted, not zeroed.
    monkeypatch.setattr(cs, "_active_dev_counts", lambda: None)
    details = cs.model_choices(details=True, enabled_only=True)
    assert all("active_devs" not in m for m in details["models"])
    assert "provider_active" not in details


def test_model_choices_includes_models_json_cost_and_enabled_filter(env, monkeypatch):
    monkeypatch.setattr(cs, "_active_dev_counts", lambda: None)  # keep Herdr out of this test
    (env.agent / "models-store.json").write_text(json.dumps({
        "google": {"models": [
            {"id": "gemini-carbon", "name": "Gemini Carbon", "contextWindow": 1048576,
             "maxTokens": 32768, "reasoning": True, "input": ["text", "image"],
             "cost": {"input": 4, "output": 20, "cacheRead": 0.2, "cacheWrite": 0}},
            {"id": "gemini-unlisted", "name": "Gemini Unlisted", "contextWindow": 500000,
             "reasoning": False},
        ]},
    }))
    (env.agent / "models.json").write_text(json.dumps({
        "providers": {
            "alibaba-maas": {"models": [
                {"id": "deepseek-flash", "name": "DeepSeek Flash", "contextWindow": 1048576,
                 "maxTokens": 65536, "reasoning": True, "input": ["text"],
                 "cost": {"input": 0.3, "output": 1.2, "cacheRead": 0.006, "cacheWrite": 0}},
            ]},
        },
    }))
    (env.agent / "settings.json").write_text(json.dumps({
        "enabledModels": ["alibaba-maas/deepseek-flash", "google/gemini-carbon"],
        "modelThinkingLevels": {"google/gemini-carbon": "xhigh"},
    }))
    monkeypatch.setattr(cs, "_list_models", lambda refresh=False: [])

    # Full details includes all models with enabled flags, costs, and modalities from Pi files only.
    full = cs.model_choices("pi-bolt", details=True)
    assert full["enabled_models"] == ["alibaba-maas/deepseek-flash", "google/gemini-carbon"]
    assert [m["id"] for m in full["models"]] == [
        "alibaba-maas/deepseek-flash", "google/gemini-carbon", "google/gemini-unlisted"
    ]
    by_id = {m["id"]: m for m in full["models"]}
    assert by_id["alibaba-maas/deepseek-flash"]["cost"] == {
        "input": 0.3, "output": 1.2, "cache_read": 0.006, "cache_write": 0.0
    }
    assert by_id["alibaba-maas/deepseek-flash"]["input"] == ["text"]
    assert by_id["alibaba-maas/deepseek-flash"]["max_output"] == 65536
    assert by_id["alibaba-maas/deepseek-flash"]["enabled"] is True
    assert by_id["google/gemini-carbon"]["default_effort"] == "xhigh"
    assert by_id["google/gemini-unlisted"]["enabled"] is False

    # --enabled restricts to enabledModels when configured.
    scoped = cs.model_choices("pi-bolt", details=True, enabled_only=True)
    assert [m["id"] for m in scoped["models"]] == [
        "alibaba-maas/deepseek-flash", "google/gemini-carbon"
    ]

    # When enabledModels is empty, --enabled falls back to the full catalog.
    (env.agent / "settings.json").write_text(json.dumps({"enabledModels": []}))
    fallback = cs.model_choices("pi-bolt", details=True, enabled_only=True)
    assert len(fallback["models"]) == 3
