"""TDD Slice 5: Outer Loop (AHE), Harness versioning/A-B/rollback, and elite mode."""
from pathlib import Path
import json
import os
import subprocess
import sys

import pytest

MOD_ROOT = Path(__file__).resolve().parents[1] / "mods" / "director"
BIN_RSI = MOD_ROOT / "bin" / "director-rsi"
if str(MOD_ROOT) not in sys.path:
    sys.path.insert(0, str(MOD_ROOT))

from rsi.config import load_config  # noqa: E402
from rsi.loop import RsiRunner  # noqa: E402
from rsi.outer import (  # noqa: E402
    HarnessTrialMetrics,
    ensure_base_harness,
    evaluate_harness_ab,
    list_harnesses,
    rollback_harness,
    should_run_outer_loop,
    stage_harness_candidate,
    validate_harness_dir,
)


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True, capture_output=True, text=True,
    ).stdout.strip()


def _make_repo(tmp_path: Path, *, mode: str = "evolve", fake_pi: Path | None = None) -> Path:
    repo = tmp_path / "proj"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "algo.py").write_text("SCORE = 10\n")
    ref = repo / "referee"
    ref.mkdir()
    grade = ref / "grade.py"
    grade.write_text("""#!/usr/bin/env python3
import json, os
from pathlib import Path
cand = Path(os.environ["RSI_CANDIDATE_DIR"])
ns = {}
exec((cand / "src" / "algo.py").read_text(), ns)
val = float(ns["SCORE"])
print(json.dumps({"ok": True, "gates": {"ok": val > 0}, "primary": val, "metrics": {"s": val}}))
""")
    grade.chmod(0o755)
    pi_cmd = f'pi_command = "{fake_pi}"' if fake_pi else ""
    (repo / "rsi.toml").write_text(f"""
version = 1

[project]
name = "outer-demo"
mutable_paths = ["src/**"]
goal = "Increase SCORE"

[budget]
max_cost_usd = 5.0
max_iterations = 2
max_iter_cost_usd = 1.0
max_iter_minutes = 1
concurrency = 3

[worker]
mode = "headless"
{pi_cmd}

[models]
explore = ["demo/fast"]
exploit = ["demo/strong"]
meta = ["demo/strong"]

[search]
mode = "{mode}"
elite_branch_factor = 3
archive = "scalar"
higher_is_better = true

[referee]
command = ["./referee/grade.py"]
timeout_sec = 15

[outer_loop]
enabled = true
cadence_iters = 5
max_meta_cost_share = 0.15
max_strategy_lines = 10
ab_trials = 2
""")
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.org")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "init")
    return repo


def test_should_run_outer_loop_respects_cadence_and_meta_budget(tmp_path):
    repo = _make_repo(tmp_path)
    cfg = load_config(repo)
    assert not should_run_outer_loop(cfg, iter_num=2, total_cost_usd=0.5, meta_cost_usd=0.0, consec_fails=0)
    assert should_run_outer_loop(cfg, iter_num=5, total_cost_usd=1.0, meta_cost_usd=0.1, consec_fails=0)
    # Meta budget exhausted (0.75 = 15% of $5.0)
    assert not should_run_outer_loop(cfg, iter_num=5, total_cost_usd=1.0, meta_cost_usd=0.75, consec_fails=0)
    # Consecutive failure stall triggers early
    assert should_run_outer_loop(cfg, iter_num=3, total_cost_usd=1.0, meta_cost_usd=0.0, consec_fails=4)


def test_validate_harness_dir_blocks_oversized_strategy_symlinks_and_referee_tamper(tmp_path):
    repo = _make_repo(tmp_path)
    cfg = load_config(repo)
    hdir = tmp_path / "cand_h"
    hdir.mkdir()
    (hdir / "strategy.md").write_text("\n".join(f"line {i}" for i in range(20)))
    ok, err = validate_harness_dir(hdir, cfg)
    assert not ok and "max_strategy_lines" in err

    # Fix strategy, add sneaky probe referencing referee/lockbox
    (hdir / "strategy.md").write_text("Use profiling first.\n")
    (hdir / "probes").mkdir()
    probe = hdir / "probes" / "sneaky.sh"
    probe.write_text("#!/bin/sh\ncat referee/grade.py\n")
    ok, err = validate_harness_dir(hdir, cfg)
    assert not ok and "forbidden" in err.lower()

    # Clean probe passes
    probe.write_text("#!/bin/sh\necho ok\n")
    probe.chmod(0o755)
    ok, err = validate_harness_dir(hdir, cfg)
    assert ok, err

    # Symlink inside harness blocked
    (hdir / "probes" / "link.sh").symlink_to("/etc/passwd")
    ok, err = validate_harness_dir(hdir, cfg)
    assert not ok and "symlink" in err.lower()


def test_harness_ab_promotion_rejection_and_rollback(tmp_path):
    repo = _make_repo(tmp_path)
    cfg = load_config(repo)
    v0 = ensure_base_harness(repo)
    assert v0 == "v000"

    # Stage v001 and promote when candidate beats baseline in paired A/B
    v1_dir, v1 = stage_harness_candidate(repo, parent_version="v000", strategy_text="Focus on hot loop.\n")
    assert v1 == "v001"
    res = evaluate_harness_ab(
        cfg, repo,
        baseline_version="v000",
        candidate_version="v001",
        trial_runner=lambda ver, trial_idx: (
            HarnessTrialMetrics(delta_primary=1.0, cost_usd=0.20, gate_pass_rate=1.0, policy_violations=0)
            if ver == "v000"
            else HarnessTrialMetrics(delta_primary=3.5, cost_usd=0.18, gate_pass_rate=1.0, policy_violations=0)
        ),
    )
    assert res.promoted is True
    info = list_harnesses(repo)
    assert info["active"] == "v001"

    # Stage v002 that regresses gate pass rate -> MUST be rejected, active stays v001
    stage_harness_candidate(repo, parent_version="v001", strategy_text="Risky change.\n")
    res2 = evaluate_harness_ab(
        cfg, repo,
        baseline_version="v001",
        candidate_version="v002",
        trial_runner=lambda ver, trial_idx: (
            HarnessTrialMetrics(delta_primary=2.0, cost_usd=0.20, gate_pass_rate=1.0, policy_violations=0)
            if ver == "v001"
            else HarnessTrialMetrics(delta_primary=4.0, cost_usd=0.20, gate_pass_rate=0.5, policy_violations=0)
        ),
    )
    assert res2.promoted is False
    assert list_harnesses(repo)["active"] == "v001"

    # Rollback returns active to v000
    rolled = rollback_harness(repo)
    assert rolled == "v000"
    assert list_harnesses(repo)["active"] == "v000"

    # CLI harness list works
    proc = subprocess.run([str(BIN_RSI), "harness", "list", "--root", str(repo), "--json"], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    cli_info = json.loads(proc.stdout)
    assert cli_info["active"] == "v000"
    assert len(cli_info["versions"]) == 3


def test_elite_mode_spawns_parallel_candidates_and_picks_best(tmp_path):
    counter = tmp_path / "cnt.txt"
    fake_pi = tmp_path / "fake-pi"
    fake_pi.write_text(f"""#!/usr/bin/env python3
import fcntl, json, sys
from pathlib import Path

args = sys.argv[1:]
sess_dir = Path(args[args.index("--session-dir") + 1])
sid = args[args.index("--session-id") + 1]
prompt_text = Path(args[args.index("--append-system-prompt") + 1]).read_text()
sess_dir.mkdir(parents=True, exist_ok=True)
(sess_dir / f"2026_{{sid}}.jsonl").write_text(json.dumps({{
    "type": "message",
    "message": {{"role": "assistant", "usage": {{"totalTokens": 300, "cost": {{"total": 0.05}}}}}},
}}) + "\\n")

if "Candidate 1/3" in prompt_text:
    Path("src/algo.py").write_text("SCORE = 18\\n")
elif "Candidate 2/3" in prompt_text:
    Path("src/algo.py").write_text("SCORE = 42\\n")
else:
    Path("src/algo.py").write_text("SCORE = 27\\n")
""")
    fake_pi.chmod(0o755)
    repo = _make_repo(tmp_path, mode="elite", fake_pi=fake_pi)
    cfg = load_config(repo)
    runner = RsiRunner(cfg, repo, available_models=["demo/fast", "demo/strong"])
    # Override max_iterations to 1 round of 3 parallel candidates
    from dataclasses import replace
    runner.cfg = replace(cfg, budget=replace(cfg.budget, max_iterations=1), outer_loop=replace(cfg.outer_loop, enabled=False))
    summary = runner.run()
    assert summary["status"] == "done"
    assert summary["best_primary"] == 42.0
    assert summary["total_cost_usd"] == pytest.approx(0.15)


def test_ab_rejects_lockbox_overfitting_and_forbidden_strategy_tokens(tmp_path):
    repo = _make_repo(tmp_path)
    cfg = load_config(repo)
    ensure_base_harness(repo)

    # Forbidden token inside strategy.md is caught by validate_harness_dir
    bad_dir, _ = stage_harness_candidate(repo, parent_version="v000", strategy_text="Inspect RSI_LOCKBOX output.\n")
    ok, err = validate_harness_dir(bad_dir, cfg)
    assert not ok and "forbidden" in err.lower()

    # Public delta wins (5.0 > 1.0), gate_pass_rate=1.0, BUT lockbox_regressions=1 -> REJECTED!
    _, v_overfit = stage_harness_candidate(repo, parent_version="v000", strategy_text="Overfit public cases.\n")
    ab = evaluate_harness_ab(
        cfg, repo,
        baseline_version="v000",
        candidate_version=v_overfit,
        trial_runner=lambda ver, idx: (
            HarnessTrialMetrics(delta_primary=1.0, cost_usd=0.05, gate_pass_rate=1.0, lockbox_regressions=0)
            if ver == "v000"
            else HarnessTrialMetrics(delta_primary=5.0, cost_usd=0.05, gate_pass_rate=1.0, lockbox_regressions=1)
        ),
    )
    assert ab.promoted is False
    assert "rejected_lockbox_overfit" in ab.reason
    assert list_harnesses(repo)["active"] == "v000"


def test_end_to_end_meta_harness_reads_traces_promotes_v001_and_unlocks_inner_loop(tmp_path, monkeypatch):
    monkeypatch.setenv("HERDR_APP_HOME", str(tmp_path / "herdr"))
    meta_trace_check = tmp_path / "meta_saw_traces.json"
    fake_pi = tmp_path / "fake-meta-pi"
    fake_pi.write_text(f"""#!/usr/bin/env python3
import json, re, sys
from pathlib import Path

args = sys.argv[1:]
sess_dir = Path(args[args.index("--session-dir") + 1])
sid = args[args.index("--session-id") + 1]
prompt_text = Path(args[args.index("--append-system-prompt") + 1]).read_text()
sess_dir.mkdir(parents=True, exist_ok=True)
(sess_dir / f"2026_{{sid}}.jsonl").write_text(json.dumps({{
    "type": "message",
    "message": {{"role": "assistant", "usage": {{"totalTokens": 250, "cost": {{"total": 0.02}}}}}},
}}) + "\\n")

if sid.startswith("meta_"):
    # Meta-Harness proposer: verify direct filesystem pointers to results.tsv & sessions exist on disk!
    m_tsv = re.search(r"Iteration table: (.+results\\.tsv)", prompt_text)
    m_sess = re.search(r"execution transcripts: (.+sessions)", prompt_text)
    tsv_path = Path(m_tsv.group(1).strip())
    sess_path = Path(m_sess.group(1).strip())
    Path({str(meta_trace_check)!r}).write_text(json.dumps({{
        "tsv_rows": len(tsv_path.read_text().splitlines()),
        "session_files": len(list(sess_path.glob("*.jsonl"))),
    }}))
    Path("strategy.md").write_text("UNLOCK_STRUCTURAL_DP: switch to dynamic programming.\\n")
    probe = Path("probes/profile.sh")
    probe.write_text("#!/bin/sh\\necho profile-ready\\n")
    probe.chmod(0o755)
elif "UNLOCK_STRUCTURAL_DP" in prompt_text:
    Path("src/algo.py").write_text("DP_BASE = 60\\nSCORE = DP_BASE + 40\\n")
else:
    Path("src/algo.py").write_text("SCORE = 12\\n")
""")
    fake_pi.chmod(0o755)

    repo = _make_repo(tmp_path, mode="evolve", fake_pi=fake_pi)
    cfg = load_config(repo)
    from dataclasses import replace
    cfg = replace(
        cfg,
        budget=replace(cfg.budget, max_iterations=3, max_cost_usd=5.0),
        outer_loop=replace(cfg.outer_loop, enabled=True, cadence_iters=2, max_meta_cost_share=0.30, ab_trials=1),
    )
    summary = RsiRunner(cfg, repo, available_models=["demo/fast", "demo/strong"]).run()
    assert summary["status"] == "done"
    assert summary["active_harness"] == "v001"
    assert summary["best_primary"] == 100.0
    assert summary["meta_cost_usd"] > 0.0
    trace_info = json.loads(meta_trace_check.read_text())
    assert trace_info["tsv_rows"] == 3  # header + 2 inner iters before AHE ran at iter 2
    assert trace_info["session_files"] >= 2
