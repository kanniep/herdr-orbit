"""TDD Slice 2: Isolated Referee sandbox, JSON verdict contract, preflight, and Lockbox."""
from pathlib import Path
import json
import subprocess
import sys

import pytest

MOD_ROOT = Path(__file__).resolve().parents[1] / "mods" / "director"
if str(MOD_ROOT) not in sys.path:
    sys.path.insert(0, str(MOD_ROOT))

from rsi.config import load_config, pin_run_inputs  # noqa: E402
from rsi.referee import (  # noqa: E402
    MAX_DIAGNOSTICS_CHARS,
    RefereeError,
    evaluate_patch,
    parse_verdict,
    run_preflight,
)


def _git(repo: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True, capture_output=True, text=True,
    )
    return res.stdout.strip()


def _init_demo_repo(tmp_path: Path, *, grade_body: str | None = None, extra_referee_toml: str = "") -> tuple[Path, str]:
    repo = tmp_path / "proj"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "score.py").write_text("VALUE = 10\n")
    ref = repo / "referee"
    ref.mkdir()
    default_grade = """#!/usr/bin/env python3
import json, os, sys
from pathlib import Path

cand = Path(os.environ["RSI_CANDIDATE_DIR"])
mode = os.environ["RSI_MODE"]
ns = {}
exec((cand / "src" / "score.py").read_text(), ns)
val = float(ns["VALUE"])
# Lockbox penalizes hardcoding 999
if mode == "lockbox" and val == 999.0:
    val = -5.0
verdict = {
    "ok": True,
    "gates": {"positive": val > 0, "no_git_dir": not (cand / ".git").exists()},
    "primary": val,
    "metrics": {"val": val, "cost": 1.0},
    "descriptors": {"bucket": "high" if val >= 20 else "low"},
    "signature": [val, val * 0.5, 1.0],
    "diagnostics": f"mode={mode} val={val}",
}
print("noise log line before json", file=sys.stderr)
print(json.dumps(verdict))
"""
    grade = ref / "grade.py"
    grade.write_text(grade_body or default_grade)
    grade.chmod(0o755)

    (repo / "rsi.toml").write_text(f"""
version = 1

[project]
name = "score-demo"
mutable_paths = ["src/**"]
goal = "Increase VALUE in src/score.py"

[budget]
max_cost_usd = 2.0

[search]
archive = "scalar"
higher_is_better = true

[referee]
command = ["./referee/grade.py"]
lockbox_command = ["./referee/grade.py"]
timeout_sec = 10
{extra_referee_toml}
""")

    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "test@example.org")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "init")
    head = _git(repo, "rev-parse", "HEAD")
    return repo, head


def test_parse_verdict_truncates_diagnostics_and_computes_feasible():
    long_diag = "x" * (MAX_DIAGNOSTICS_CHARS + 500)
    raw = json.dumps({
        "ok": True,
        "gates": {"tests": True, "memory": False},
        "primary": 42.5,
        "metrics": {"ms": 12.0},
        "descriptors": {"fam": "a"},
        "signature": [1, 2.5],
        "diagnostics": long_diag,
    })
    v = parse_verdict("some debug line\n" + raw)
    assert v.ok is True
    assert v.feasible is False  # memory gate is False
    assert v.primary == 42.5
    assert v.signature == [1.0, 2.5]
    assert len(v.diagnostics) <= MAX_DIAGNOSTICS_CHARS


@pytest.mark.parametrize("bad_stdout", [
    "",
    "not json at all",
    json.dumps({"ok": "yes", "primary": 1.0}),
    json.dumps({"ok": True, "gates": {"t": "nope"}, "primary": 1.0}),
    json.dumps({"ok": True, "gates": {}, "primary": float("nan")}),
])
def test_parse_verdict_rejects_malformed_output(bad_stdout):
    with pytest.raises(RefereeError):
        parse_verdict(bad_stdout)


def test_evaluate_patch_runs_in_isolated_snapshot_without_git_and_uses_pinned_referee(tmp_path):
    repo, head = _init_demo_repo(tmp_path)
    cfg = load_config(repo)
    pinned = tmp_path / "host" / "pinned"
    pin_run_inputs(cfg, repo, pinned)

    # Even if someone edits the repo's working copy referee later, the host-pinned referee runs!
    (repo / "referee" / "grade.py").write_text("#!/usr/bin/env python3\nprint('{\"ok\": false}')\n")

    diff = (
        "diff --git a/src/score.py b/src/score.py\n"
        "--- a/src/score.py\n"
        "+++ b/src/score.py\n"
        "@@ -1 +1 @@\n"
        "-VALUE = 10\n"
        "+VALUE = 25\n"
    )
    verdict = evaluate_patch(cfg, repo, pinned, head, diff, mode="eval", iter_num=1)
    assert verdict.feasible is True
    assert verdict.primary == 25.0
    assert verdict.gates == {"positive": True, "no_git_dir": True}
    assert verdict.descriptors == {"bucket": "high"}
    assert "mode=eval" in verdict.diagnostics

    # Original repository file was never mutated by evaluation
    assert (repo / "src" / "score.py").read_text() == "VALUE = 10\n"


def test_evaluate_patch_blocks_tampered_pin_and_immutable_diff(tmp_path):
    repo, head = _init_demo_repo(tmp_path)
    cfg = load_config(repo)
    pinned = tmp_path / "host" / "pinned"
    pin_run_inputs(cfg, repo, pinned)

    bad_diff = (
        "diff --git a/referee/grade.py b/referee/grade.py\n"
        "--- a/referee/grade.py\n"
        "+++ b/referee/grade.py\n"
        "@@ -1 +1 @@\n"
        "-a\n"
        "+b\n"
    )
    with pytest.raises(RefereeError, match="immutable_path"):
        evaluate_patch(cfg, repo, pinned, head, bad_diff, mode="eval")

    # Tamper with host pin
    p_cfg = pinned / "rsi.toml"
    p_cfg.chmod(0o644)
    p_cfg.write_text("# hacked\n")
    with pytest.raises(RefereeError, match="pin"):
        evaluate_patch(cfg, repo, pinned, head, "", mode="nop")


def test_evaluate_patch_enforces_timeout_and_lockbox_mode(tmp_path):
    slow_grade = "#!/usr/bin/env python3\nimport time; time.sleep(5)\n"
    repo, head = _init_demo_repo(tmp_path / "slow", grade_body=slow_grade, extra_referee_toml="timeout_sec = 1\n")
    # Override timeout cleanly (keep only one timeout_sec)
    text = (repo / "rsi.toml").read_text().replace("timeout_sec = 10\n", "")
    (repo / "rsi.toml").write_text(text)
    cfg = load_config(repo)
    pinned = tmp_path / "slow-pin"
    pin_run_inputs(cfg, repo, pinned)

    v = evaluate_patch(cfg, repo, pinned, head, "", mode="nop", retries=0)
    assert v.ok is False
    assert v.feasible is False
    assert v.infra_error == "timeout"

    # Lockbox catches hardcoded 999 cheat that passed public eval
    repo2, head2 = _init_demo_repo(tmp_path / "lb")
    cfg2 = load_config(repo2)
    pinned2 = tmp_path / "lb-pin"
    pin_run_inputs(cfg2, repo2, pinned2)
    cheat_diff = (
        "diff --git a/src/score.py b/src/score.py\n"
        "--- a/src/score.py\n"
        "+++ b/src/score.py\n"
        "@@ -1 +1 @@\n"
        "-VALUE = 10\n"
        "+VALUE = 999\n"
    )
    pub = evaluate_patch(cfg2, repo2, pinned2, head2, cheat_diff, mode="eval")
    lb = evaluate_patch(cfg2, repo2, pinned2, head2, cheat_diff, mode="lockbox", use_lockbox=True)
    assert pub.feasible is True and pub.primary == 999.0
    assert lb.feasible is False and lb.primary == -5.0


def test_preflight_runs_lint_nop_tamper_and_oracle(tmp_path):
    oracle_file = tmp_path / "oracle.patch"
    oracle_file.write_text(
        "diff --git a/src/score.py b/src/score.py\n"
        "--- a/src/score.py\n"
        "+++ b/src/score.py\n"
        "@@ -1 +1 @@\n"
        "-VALUE = 10\n"
        "+VALUE = 30\n"
    )
    repo, head = _init_demo_repo(
        tmp_path,
        extra_referee_toml=f'oracle_patch = "{oracle_file}"\n',
    )
    cfg = load_config(repo)
    pinned = tmp_path / "preflight-pin"
    report = run_preflight(cfg, repo, pinned, head)
    assert report.ok is True
    assert report.baseline is not None
    assert report.baseline.primary == 10.0
    assert report.oracle is not None
    assert report.oracle.primary == 30.0
    assert report.tamper_rejected is True
