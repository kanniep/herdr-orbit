"""TDD Slice 4: End-to-end RSI inner loop, real-time $ circuit breaker, CLI, and promote."""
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
from rsi.loop import RsiRunner, promote_elite  # noqa: E402
from rsi.worker import build_pi_argv, read_session_cost  # noqa: E402


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True, capture_output=True, text=True,
    ).stdout.strip()


def _make_fake_pi(tmp_path: Path, script_body: str) -> Path:
    fake = tmp_path / "fake-pi-bolt"
    fake.write_text("#!/usr/bin/env python3\n" + script_body, encoding="utf-8")
    fake.chmod(0o755)
    return fake


def _make_test_repo(tmp_path: Path, fake_pi: Path, *, max_cost: float = 2.0, max_iters: int = 4, max_iter_cost: float = 1.0) -> Path:
    repo = tmp_path / "target"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "algo.py").write_text("SCORE = 10\n")
    ref = repo / "referee"
    ref.mkdir()
    grade = ref / "grade.py"
    grade.write_text("""#!/usr/bin/env python3
import json, os
from pathlib import Path

cand = Path(os.environ["RSI_CANDIDATE_DIR"])
mode = os.environ["RSI_MODE"]
ns = {}
exec((cand / "src" / "algo.py").read_text(), ns)
val = float(ns["SCORE"])
if mode == "lockbox":
    val = val - 1.0
print(json.dumps({
    "ok": True,
    "gates": {"positive": val > 0},
    "primary": val,
    "metrics": {"score": val},
    "descriptors": {"tier": "high" if val >= 20 else "low"},
    "diagnostics": f"score={val}",
}))
""")
    grade.chmod(0o755)
    (repo / "rsi.toml").write_text(f"""
version = 1

[project]
name = "algo-opt"
base_branch = "main"
output_branch = "rsi/best"
mutable_paths = ["src/**"]
goal = "Increase SCORE in src/algo.py"

[budget]
max_cost_usd = {max_cost}
max_iterations = {max_iters}
max_iter_cost_usd = {max_iter_cost}
max_iter_minutes = 1
max_consecutive_fails = 5

[worker]
mode = "headless"
pi_command = "{fake_pi}"
exclude_tools = ["ask_user_question"]

[models]
explore = ["demo/fast"]
exploit = ["demo/strong"]
meta = ["demo/strong"]
bandit = "ucb1"

[search]
mode = "evolve"
archive = "map-elites"
higher_is_better = true

[search.map_elites]
axes = ["tier"]

[referee]
command = ["./referee/grade.py"]
lockbox_command = ["./referee/grade.py"]
timeout_sec = 10

[outer_loop]
enabled = false
""")
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.org")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "init")
    return repo


def test_build_pi_argv_includes_isolation_and_exclude_tools(tmp_path):
    fake_pi = _make_fake_pi(tmp_path, "pass\n")
    repo = _make_test_repo(tmp_path, fake_pi)
    cfg = load_config(repo)
    argv = build_pi_argv(
        cfg,
        session_dir=tmp_path / "sess",
        session_id="abc-123",
        model="demo/strong",
        effort="high",
        prompt_file=tmp_path / "p.md",
        extensions=[tmp_path / "ext.ts"],
        mode="headless",
        task_msg="go",
    )
    assert "--session-dir" in argv
    assert "--session-id" in argv and "abc-123" in argv
    assert "--exclude-tools" in argv and "ask_user_question" in argv
    assert "-e" in argv and str(tmp_path / "ext.ts") in argv
    assert "--mode" in argv and "json" in argv and "-p" in argv


def test_read_session_cost_parses_pi_jsonl(tmp_path):
    sess = tmp_path / "sessions"
    sess.mkdir()
    f = sess / "2026-12-28T00-00-00_sid1.jsonl"
    f.write_text("\n".join([
        json.dumps({"type": "session", "id": "sid1"}),
        json.dumps({"type": "message", "message": {"role": "assistant", "usage": {
            "input": 1000, "output": 200, "cacheRead": 500, "totalTokens": 1700, "cost": {"total": 0.12},
        }}}),
        json.dumps({"type": "message", "message": {"role": "assistant", "usage": {
            "input": 500, "output": 100, "cacheRead": 200, "totalTokens": 800, "cost": {"total": 0.08},
        }}}),
    ]) + "\n")
    usage = read_session_cost(sess, "sid1")
    assert usage.cost_usd == pytest.approx(0.20)
    assert usage.turns == 2
    assert usage.total_tokens == 2500


def test_end_to_end_inner_loop_improves_blocks_cycles_tamper_and_runs_lockbox(tmp_path):
    counter = tmp_path / "counter.txt"
    fake_pi = _make_fake_pi(tmp_path, f"""
import json, sys
from pathlib import Path

args = sys.argv[1:]
sess_dir = Path(args[args.index("--session-dir") + 1])
sid = args[args.index("--session-id") + 1]
sess_dir.mkdir(parents=True, exist_ok=True)
(sess_dir / f"2026_{{sid}}.jsonl").write_text(json.dumps({{
    "type": "message",
    "message": {{"role": "assistant", "usage": {{"totalTokens": 500, "cost": {{"total": 0.10}}}}}},
}}) + "\\n")

cnt_file = Path({str(counter)!r})
n = int(cnt_file.read_text()) + 1 if cnt_file.exists() else 1
cnt_file.write_text(str(n))

if n == 1:
    Path("src/algo.py").write_text("SCORE = 25\\n")
elif n == 2:
    Path("referee/grade.py").write_text("# tampered\\n")
elif n in (3, 4):
    Path("src/algo.py").write_text("SCORE = -5\\n")
""")
    repo = _make_test_repo(tmp_path, fake_pi, max_cost=2.0, max_iters=4)
    cfg = load_config(repo)
    runner = RsiRunner(cfg, repo, available_models=["demo/fast", "demo/strong"])
    summary = runner.run()

    assert summary["status"] == "done"
    assert summary["best_primary"] == 25.0
    assert summary["total_cost_usd"] == pytest.approx(0.40)

    run_dir = Path(summary["run_dir"])
    tsv_lines = (run_dir / "results.tsv").read_text().splitlines()
    assert len(tsv_lines) == 5  # header + 4 iters
    statuses = [ln.split("\t")[6] for ln in tsv_lines[1:]]
    assert statuses[0] == "accepted"
    assert statuses[1] == "rejected_policy"
    assert statuses[2] == "gate_failed"
    assert statuses[3] == "rejected_cycle"

    # Lockbox ran at finalize and morning_report.md was written
    lockbox = json.loads((run_dir / "lockbox.json").read_text())
    assert any(row["primary"] == 24.0 for row in lockbox["results"])
    report_md = (run_dir / "morning_report.md").read_text()
    assert "Lockbox" in report_md and "25.0" in report_md

    # Promote winning elite to output branch without touching main
    assert _git(repo, "branch", "--show-current") == "main"
    assert (repo / "src" / "algo.py").read_text() == "SCORE = 10\n"
    branch = promote_elite(repo, summary["run_id"], summary["best_id"])
    assert branch == "rsi/best"
    assert _git(repo, "show", "rsi/best:src/algo.py").strip() == "SCORE = 25"


def test_realtime_cost_circuit_breaker_kills_runaway_worker(tmp_path):
    fake_pi = _make_fake_pi(tmp_path, """
import json, sys, time
from pathlib import Path

args = sys.argv[1:]
sess_dir = Path(args[args.index("--session-dir") + 1])
sid = args[args.index("--session-id") + 1]
sess_dir.mkdir(parents=True, exist_ok=True)
(sess_dir / f"2026_{sid}.jsonl").write_text(json.dumps({
    "type": "message",
    "message": {"role": "assistant", "usage": {"totalTokens": 99999, "cost": {"total": 1.50}}},
}) + "\\n")
time.sleep(30)
""")
    repo = _make_test_repo(tmp_path, fake_pi, max_cost=0.50, max_iters=3, max_iter_cost=0.25)
    cfg = load_config(repo)
    runner = RsiRunner(cfg, repo, available_models=["demo/fast", "demo/strong"], poll_interval=0.1)
    summary = runner.run()
    assert summary["stop_reason"] == "cost_cap"
    assert summary["iterations"] == 1
    run_dir = Path(summary["run_dir"])
    rows = (run_dir / "results.tsv").read_text().splitlines()[1:]
    assert "iter_cost_cap" in rows[0] or "run_cost_cap" in rows[0]


def test_director_rsi_cli_init_lint_preflight_and_status(tmp_path):
    assert BIN_RSI.is_file() and os.access(BIN_RSI, os.X_OK)
    repo = tmp_path / "fresh"
    repo.mkdir()
    (repo / "src").mkdir()
    (repo / "src" / "app.py").write_text("x = 1\n")
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.org")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "init")

    r_init = subprocess.run([str(BIN_RSI), "init", "--root", str(repo)], capture_output=True, text=True)
    assert r_init.returncode == 0, r_init.stderr
    assert (repo / "rsi.toml").is_file()
    assert (repo / "referee" / "grade.py").is_file()

    r_lint = subprocess.run([str(BIN_RSI), "lint", "--root", str(repo), "--json"], capture_output=True, text=True)
    assert r_lint.returncode == 0, r_lint.stderr
    lint_data = json.loads(r_lint.stdout)
    assert lint_data["ok"] is True

    r_dash = subprocess.run([str(BIN_RSI), "dashboard", "--root", str(repo), "--json"], capture_output=True, text=True)
    assert r_dash.returncode == 0, r_dash.stderr
    dash_data = json.loads(r_dash.stdout)
    assert dash_data["ok"] is True and dash_data["configured"] is True
    assert dash_data["harnesses"]["active"] == "v000"

    # Simulate copy-mode install (~/.local/bin/director-rsi) resolving rsi package from HERDR_APP_HOME
    fake_bin_dir = tmp_path / "copied-bin"
    fake_bin_dir.mkdir()
    copied = fake_bin_dir / "director-rsi"
    copied.write_bytes(BIN_RSI.read_bytes())
    copied.chmod(0o755)
    fake_herdr = tmp_path / "herdr-home"
    (fake_herdr / "mods").mkdir(parents=True)
    os.symlink(BIN_RSI.parents[1], fake_herdr / "mods" / "director")
    env = dict(os.environ, HERDR_APP_HOME=str(fake_herdr))
    r_copy = subprocess.run([str(copied), "lint", "--root", str(repo), "--json"], env=env, capture_output=True, text=True)
    assert r_copy.returncode == 0, r_copy.stderr
    assert json.loads(r_copy.stdout)["ok"] is True


def test_worker_isolates_pi_sawtooth_memory_per_trial_and_seeds_only_must_rules(tmp_path, monkeypatch):
    monkeypatch.setenv("HERDR_APP_HOME", str(tmp_path / "herdr"))
    fake_agent = tmp_path / "pi-agent"
    monkeypatch.setenv("PI_CODING_AGENT_DIR", str(fake_agent))
    env_log = tmp_path / "worker_envs.jsonl"
    fake_pi = _make_fake_pi(
        tmp_path,
        f"""
import json, os, sys
from pathlib import Path

args = sys.argv[1:]
sid = args[args.index("--session-id") + 1]
prompt_text = Path(args[args.index("--append-system-prompt") + 1]).read_text()
mem_dir = Path(os.environ["PI_SAWTOOTH_MEMORY_DIR"])
# Simulate trial 1 writing a detached-HEAD session handoff that MUST NOT leak into trial 2
seeded = sorted(p.name for p in mem_dir.rglob('*.md'))
(mem_dir / 'memories' / 'leak').mkdir(parents=True, exist_ok=True)
(mem_dir / 'memories' / 'leak' / f'{{sid}}_handoff.md').write_text('---\\ntype: session\\n---\\nleaked\\n')
with Path({str(env_log)!r}).open('a') as fh:
    fh.write(json.dumps({{
        "sid": sid,
        "mem": str(mem_dir),
        "rec": os.environ.get("PI_SAWTOOTH_PROJECT_DIR"),
        "bg": os.environ.get("PI_SAWTOOTH_DISABLE_BG_SYNC"),
        "seeded": seeded,
        "has_stall_directive": "Anti-stall structural directive" in prompt_text,
    }}) + "\\n")
# Emit failing hyperparameter-only tweaks on iters 1 & 2, then structural win on iter 3
rows = Path({str(env_log)!r}).read_text().splitlines()
n = len(rows)
if n in (1, 2):
    Path("src/algo.py").write_text(f"SCORE = {{-n}}\\n")
else:
    Path("src/algo.py").write_text("BASE = 20\\nSCORE = BASE + 15\\n")
""",
    )
    repo = _make_test_repo(tmp_path, fake_pi, max_iters=3)
    root_sha8 = _git(repo, "rev-list", "--max-parents=0", "HEAD")[:8]
    base_slug = fake_agent / "memory" / "memories" / f"target-{root_sha8}"
    base_slug.mkdir(parents=True)
    (base_slug / "20261225-010000-must.md").write_text("---\ntype: project\ntitle: MUST keep offline\n---\nrule\n")
    (base_slug / "20261226-010000-dec.md").write_text("---\ntype: project\ntitle: DECISION old pref\n---\npref\n")
    (base_slug / "20261227-010000-sess.md").write_text("---\ntype: session\ntitle: Handoff\n---\nbaton\n")

    cfg = load_config(repo)
    summary = RsiRunner(cfg, repo, available_models=["demo/fast", "demo/strong"]).run()
    run_dir = Path(summary["run_dir"])
    records = [json.loads(line) for line in env_log.read_text().splitlines()]
    assert len(records) == 3
    # Every trial gets its own isolated sawtooth directory seeded ONLY with verified MUST rules
    assert len({r['mem'] for r in records}) == 3
    for r in records:
        assert r["mem"] == str(run_dir / "sawtooth" / r["sid"] / "memory")
        assert r["rec"] == str(run_dir / "sawtooth" / r["sid"] / "records")
        assert r["bg"] == "1"
        assert r["seeded"] == ["20261225-010000-must.md"]
    # After 2 failed constant-tuning attempts, iteration 3 receives the anti-stall structural directive
    assert records[0]["has_stall_directive"] is False
    assert records[2]["has_stall_directive"] is True
    assert summary["best_primary"] == 35.0
