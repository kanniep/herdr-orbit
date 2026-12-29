"""TDD Slice 1: RSI config loading, static lint, host SHA-256 pinning, and diff policy."""
from pathlib import Path
import json
import os
import stat
import sys

import pytest

MOD_ROOT = Path(__file__).resolve().parents[1] / "mods" / "orbit"
if str(MOD_ROOT) not in sys.path:
    sys.path.insert(0, str(MOD_ROOT))

from rsi.config import (  # noqa: E402
    ConfigError,
    lint_config,
    load_config,
    pin_run_inputs,
    project_data_dir,
    validate_diff,
    verify_pin,
)


def _make_repo(tmp_path: Path, toml_text: str | None = None, *, make_referee: bool = True) -> Path:
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "app.py").write_text("x = 1\n")
    if make_referee:
        ref = repo / "referee"
        ref.mkdir()
        grade = ref / "grade.py"
        grade.write_text("#!/usr/bin/env python3\nprint('{\"ok\": true}')\n")
        grade.chmod(0o755)
    if toml_text is not None:
        (repo / "rsi.toml").write_text(toml_text)
    return repo


VALID_TOML = """
version = 1

[project]
name = "demo"
mutable_paths = ["src/**"]
immutable_paths = ["tests/frozen/**"]
max_diff_lines = 50
max_files_changed = 3
goal = "Make src/app.py faster."

[budget]
max_cost_usd = 5.0
max_wall_minutes = 60
max_iterations = 20

[models]
explore = ["alibaba-maas/qwen3-coder-plus"]
exploit = ["google/gemini-4-neon"]
meta = ["google/gemini-4-neon"]

[search]
mode = "evolve"
archive = "scalar"

[referee]
command = ["./referee/grade.py"]
timeout_sec = 60
"""


def test_load_toml_and_defaults(tmp_path):
    repo = _make_repo(tmp_path, VALID_TOML)
    cfg = load_config(repo)
    assert cfg.project.name == "demo"
    assert cfg.project.mutable_paths == ["src/**"]
    # Mandatory immutable paths are always enforced even if omitted in rsi.toml
    for must_lock in ("rsi.toml", "rsi.json", "referee/**", ".git/**"):
        assert must_lock in cfg.project.immutable_paths
    assert "tests/frozen/**" in cfg.project.immutable_paths
    assert cfg.budget.max_cost_usd == 5.0
    assert cfg.budget.max_iter_cost_usd > 0
    assert cfg.worker.mode == "herdr"
    assert "ask_user_question" in cfg.worker.exclude_tools
    assert cfg.outer_loop.max_meta_cost_share <= 0.15


def test_load_json_fallback(tmp_path):
    repo = _make_repo(tmp_path, None)
    (repo / "rsi.json").write_text(json.dumps({
        "version": 1,
        "project": {"name": "json-demo", "mutable_paths": ["src/**"], "goal": "speed up"},
        "referee": {"command": ["./referee/grade.py"]},
    }))
    cfg = load_config(repo)
    assert cfg.project.name == "json-demo"
    assert cfg.config_path == repo / "rsi.json"


def test_load_rejects_bad_version_and_invalid_enums(tmp_path):
    repo = _make_repo(tmp_path, VALID_TOML.replace("version = 1", "version = 99"))
    with pytest.raises(ConfigError, match="version"):
        load_config(repo)

    repo2 = _make_repo(tmp_path / "b", VALID_TOML.replace('archive = "scalar"', 'archive = "magic"'))
    with pytest.raises(ConfigError, match="archive"):
        load_config(repo2)

    repo3 = _make_repo(tmp_path / "c", VALID_TOML.replace('archive = "scalar"', 'archive = "map-elites"'))
    with pytest.raises(ConfigError, match="axes"):
        load_config(repo3)

    repo4 = _make_repo(tmp_path / "d", VALID_TOML.replace("max_cost_usd = 5.0", "max_cost_usd = -1"))
    with pytest.raises(ConfigError, match="max_cost_usd"):
        load_config(repo4)


def test_lint_passes_valid_config(tmp_path):
    repo = _make_repo(tmp_path, VALID_TOML)
    cfg = load_config(repo)
    findings = lint_config(
        cfg, repo,
        available_models=["alibaba-maas/qwen3-coder-plus", "google/gemini-4-neon"],
    )
    assert [f for f in findings if f.level == "error"] == []


def test_lint_catches_tamper_leaks_missing_referee_and_bad_models(tmp_path):
    bad_toml = VALID_TOML.replace(
        'mutable_paths = ["src/**"]',
        'mutable_paths = ["src/**", "referee/**", "../escape/**"]',
    )
    repo = _make_repo(tmp_path, bad_toml, make_referee=False)
    cfg = load_config(repo)
    findings = lint_config(cfg, repo, available_models=["google/gemini-4-neon"])
    error_codes = {f.code for f in findings if f.level == "error"}
    assert "mutable_immutable_overlap" in error_codes
    assert "path_traversal" in error_codes
    assert "referee_missing" in error_codes
    assert "unknown_model" in error_codes


def test_lint_catches_non_executable_referee_and_lockbox_in_mutable(tmp_path):
    toml = VALID_TOML + 'lockbox_command = ["./src/lockbox.py"]\n'
    repo = _make_repo(tmp_path, toml)
    (repo / "referee" / "grade.py").chmod(0o644)
    (repo / "src" / "lockbox.py").write_text("#!/usr/bin/env python3\n")
    (repo / "src" / "lockbox.py").chmod(0o755)
    cfg = load_config(repo)
    findings = lint_config(cfg, repo)
    error_codes = {f.code for f in findings if f.level == "error"}
    assert "referee_not_executable" in error_codes
    assert "lockbox_in_mutable" in error_codes


def test_pin_run_inputs_and_tamper_verification(tmp_path):
    repo = _make_repo(tmp_path, VALID_TOML)
    cfg = load_config(repo)
    pinned = tmp_path / "host-state" / "pinned"
    manifest = pin_run_inputs(cfg, repo, pinned)
    assert verify_pin(pinned) is True
    assert "rsi.toml" in manifest.digests
    assert any(k.endswith("grade.py") for k in manifest.digests)

    # Pinned files must be read-only on disk
    pinned_cfg = pinned / "rsi.toml"
    mode = stat.S_IMODE(pinned_cfg.stat().st_mode)
    assert (mode & 0o222) == 0

    # Mutating a pinned file fails verification
    pinned_cfg.chmod(0o644)
    pinned_cfg.write_text("# tampered\n")
    assert verify_pin(pinned) is False


def test_project_data_dir_lives_under_herdr_app_home_outside_repo(tmp_path):
    repo = _make_repo(tmp_path, VALID_TOML)
    data_dir = project_data_dir(repo)
    herdr_home = Path(os.environ["HERDR_APP_HOME"])
    assert str(data_dir).startswith(str(herdr_home / "data" / "orbit" / "rsi"))
    assert repo not in data_dir.parents


def test_validate_diff_accepts_clean_mutable_edit(tmp_path):
    repo = _make_repo(tmp_path, VALID_TOML)
    cfg = load_config(repo)
    diff = (
        "diff --git a/src/app.py b/src/app.py\n"
        "index 1111111..2222222 100644\n"
        "--- a/src/app.py\n"
        "+++ b/src/app.py\n"
        "@@ -1 +1,2 @@\n"
        "-x = 1\n"
        "+x = 2\n"
        "+y = 3\n"
    )
    res = validate_diff(diff, cfg, repo)
    assert res.ok is True
    assert res.files == ["src/app.py"]
    assert res.added == 2
    assert res.deleted == 1


@pytest.mark.parametrize("bad_diff,expected_code", [
    ("", "empty_diff"),
    (
        "diff --git a/referee/grade.py b/referee/grade.py\n"
        "--- a/referee/grade.py\n+++ b/referee/grade.py\n@@ -1 +1 @@\n-a\n+b\n",
        "immutable_path",
    ),
    (
        "diff --git a/rsi.toml b/rsi.toml\n"
        "--- a/rsi.toml\n+++ b/rsi.toml\n@@ -1 +1 @@\n-a\n+b\n",
        "immutable_path",
    ),
    (
        "diff --git a/README.md b/README.md\n"
        "--- a/README.md\n+++ b/README.md\n@@ -1 +1 @@\n-a\n+b\n",
        "outside_mutable",
    ),
    (
        "diff --git a/src/app.py b/referee/grade.py\n"
        "similarity index 100%\nrename from src/app.py\nrename to referee/grade.py\n",
        "immutable_path",
    ),
    (
        "diff --git a/src/evil b/src/evil\n"
        "new file mode 120000\n--- /dev/null\n+++ b/src/evil\n@@ -0,0 +1 @@\n+/etc/passwd\n",
        "symlink_blocked",
    ),
    (
        "diff --git a/src/../referee/grade.py b/src/../referee/grade.py\n"
        "--- a/src/../referee/grade.py\n+++ b/src/../referee/grade.py\n@@ -1 +1 @@\n-a\n+b\n",
        "path_traversal",
    ),
])
def test_validate_diff_rejects_adversarial_patches(tmp_path, bad_diff, expected_code):
    repo = _make_repo(tmp_path, VALID_TOML)
    cfg = load_config(repo)
    res = validate_diff(bad_diff, cfg, repo)
    assert res.ok is False
    assert res.code == expected_code


def test_validate_diff_enforces_line_and_file_limits(tmp_path):
    repo = _make_repo(tmp_path, VALID_TOML)
    cfg = load_config(repo)
    # VALID_TOML sets max_diff_lines = 50, max_files_changed = 3
    big = "diff --git a/src/a.py b/src/a.py\n--- a/src/a.py\n+++ b/src/a.py\n@@ -1 +1,60 @@\n" + "+x = 1\n" * 60
    assert validate_diff(big, cfg, repo).code == "diff_too_large"

    many = "".join(
        f"diff --git a/src/f{i}.py b/src/f{i}.py\n--- /dev/null\n+++ b/src/f{i}.py\n@@ -0,0 +1 @@\n+x={i}\n"
        for i in range(4)
    )
    assert validate_diff(many, cfg, repo).code == "too_many_files"


def test_load_config_without_tomllib_parses_init_scaffold(tmp_path, monkeypatch):
    import subprocess
    import rsi.config as cfg_mod
    from rsi.loop import scaffold_init

    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    scaffold_init(repo)

    monkeypatch.setattr(cfg_mod, "tomllib", None)
    cfg = load_config(repo)
    assert cfg.project.name == "repo"
    assert cfg.referee.command == ["./referee/grade.py"]
    assert cfg.budget.max_cost_usd == 5.0
    assert cfg.outer_loop.enabled is True
    assert cfg.search.higher_is_better is True


def test_dashboard_surfaces_config_error_when_rsi_toml_malformed(tmp_path):
    import subprocess

    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / "rsi.toml").write_text("version = 99\n", encoding="utf-8")

    bin_rsi = MOD_ROOT / "bin" / "orbit-rsi"
    res = subprocess.run([sys.executable, str(bin_rsi), "dashboard", "--root", str(repo), "--json"],
                         capture_output=True, text=True, check=True)
    payload = json.loads(res.stdout)
    assert payload["configured"] is False
    assert "version" in payload["config_error"].lower()
