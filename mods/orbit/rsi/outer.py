"""Outer Loop — Automated Harness Engineering (AHE) with versioned harnesses, A/B promotion & rollback."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
from typing import Any, Callable
import uuid

from rsi.config import RsiConfig, project_data_dir
from rsi.worker import run_worker


ALLOWED_TOP_ENTRIES = {"strategy.md", "probes", "extensions", "routing_overrides.json", "manifest.json"}
FORBIDDEN_PATTERNS = (
    re.compile(r"\breferee[/\\]", re.IGNORECASE),
    re.compile(r"\brsi\.(toml|json)\b", re.IGNORECASE),
    re.compile(r"\blockbox\b", re.IGNORECASE),
    re.compile(r"RSI_LOCKBOX", re.IGNORECASE),
)


@dataclass(frozen=True)
class HarnessTrialMetrics:
    delta_primary: float
    cost_usd: float
    gate_pass_rate: float
    policy_violations: int = 0
    infra_errors: int = 0
    lockbox_regressions: int = 0


@dataclass(frozen=True)
class AbEvalResult:
    promoted: bool
    baseline_version: str
    candidate_version: str
    baseline_mean_delta: float
    candidate_mean_delta: float
    baseline_mean_cost: float
    candidate_mean_cost: float
    baseline_gate_rate: float
    candidate_gate_rate: float
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "promoted": self.promoted,
            "baseline_version": self.baseline_version,
            "candidate_version": self.candidate_version,
            "baseline_mean_delta": self.baseline_mean_delta,
            "candidate_mean_delta": self.candidate_mean_delta,
            "baseline_mean_cost": self.baseline_mean_cost,
            "candidate_mean_cost": self.candidate_mean_cost,
            "baseline_gate_rate": self.baseline_gate_rate,
            "candidate_gate_rate": self.candidate_gate_rate,
            "reason": self.reason,
        }


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def harnesses_root(repo_root: Path | str) -> Path:
    return project_data_dir(repo_root) / "harnesses"


def _set_active_symlink(hroot: Path, version: str) -> None:
    target = hroot / version
    if not target.is_dir():
        raise FileNotFoundError(f"Harness version not found: {target}")
    tmp_link = hroot / f".active.{os.getpid()}.tmp"
    if tmp_link.exists() or tmp_link.is_symlink():
        tmp_link.unlink()
    tmp_link.symlink_to(version)
    os.replace(tmp_link, hroot / "active")


def _write_manifest(vdir: Path, data: dict[str, Any]) -> None:
    tmp = vdir / "manifest.json.tmp"
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(vdir / "manifest.json")


def _read_manifest(vdir: Path) -> dict[str, Any]:
    mf = vdir / "manifest.json"
    if not mf.is_file():
        return {"version": vdir.name, "status": "unknown"}
    return json.loads(mf.read_text(encoding="utf-8"))


def ensure_base_harness(repo_root: Path | str) -> str:
    """Ensure v000 and the active symlink exist; return current active version."""
    hroot = harnesses_root(repo_root)
    hroot.mkdir(parents=True, exist_ok=True)
    v0 = hroot / "v000"
    if not v0.is_dir():
        v0.mkdir(parents=True, exist_ok=True)
        (v0 / "strategy.md").write_text("", encoding="utf-8")
        (v0 / "probes").mkdir(exist_ok=True)
        (v0 / "extensions").mkdir(exist_ok=True)
        _write_manifest(v0, {
            "version": "v000",
            "parent_version": None,
            "created_at": _now_iso(),
            "status": "promoted",
        })
    active = hroot / "active"
    if not active.exists() and not active.is_symlink():
        _set_active_symlink(hroot, "v000")
    return active.resolve().name


def next_harness_version(hroot: Path) -> str:
    nums = []
    if hroot.is_dir():
        for p in hroot.iterdir():
            if p.is_dir() and re.fullmatch(r"v\d{3,}", p.name):
                nums.append(int(p.name[1:]))
    nxt = (max(nums) + 1) if nums else 0
    return f"v{nxt:03d}"


def should_run_outer_loop(
    cfg: RsiConfig,
    *,
    iter_num: int,
    total_cost_usd: float,
    meta_cost_usd: float,
    consec_fails: int,
    last_outer_iter: int = 0,
) -> bool:
    """Decide whether to trigger an Automated Harness Engineering (AHE) cycle."""
    if not cfg.outer_loop.enabled:
        return False
    meta_cap = cfg.budget.max_cost_usd * cfg.outer_loop.max_meta_cost_share
    if meta_cost_usd >= meta_cap - 1e-9:
        return False
    if total_cost_usd >= cfg.budget.max_cost_usd:
        return False
    cadence_hit = iter_num > 0 and (iter_num % cfg.outer_loop.cadence_iters == 0)
    stall_threshold = max(3, cfg.budget.max_consecutive_fails // 2)
    if last_outer_iter > 0 and not cadence_hit and (iter_num - last_outer_iter) < max(2, stall_threshold):
        return False
    stall_hit = consec_fails >= stall_threshold
    return cadence_hit or stall_hit


def validate_harness_dir(hdir: Path | str, cfg: RsiConfig) -> tuple[bool, str]:
    """Verify a candidate harness strictly adheres to outer-loop safety and size rules."""
    root = Path(hdir)
    if not root.is_dir():
        return False, "harness directory does not exist"

    for child in root.iterdir():
        if child.is_symlink():
            return False, f"Symlink blocked inside harness: {child.name}"
        if child.name not in ALLOWED_TOP_ENTRIES:
            return False, f"Disallowed top-level harness entry: {child.name}"

    strat = root / "strategy.md"
    if strat.is_file():
        strat_text = strat.read_text(encoding="utf-8", errors="replace")
        lines = strat_text.splitlines()
        if len(lines) > cfg.outer_loop.max_strategy_lines:
            return False, f"strategy.md exceeds max_strategy_lines ({len(lines)} > {cfg.outer_loop.max_strategy_lines})"
        for pat in FORBIDDEN_PATTERNS:
            if pat.search(strat_text):
                return False, f"Forbidden reference ({pat.pattern}) inside harness/strategy.md"

    for sub in ("probes", "extensions"):
        sdir = root / sub
        if not sdir.exists():
            continue
        if sdir.is_symlink() or not sdir.is_dir():
            return False, f"Symlink or non-directory blocked: {sub}"
        for p in sdir.rglob("*"):
            if p.is_symlink():
                return False, f"Symlink blocked inside harness/{sub}: {p.name}"
            if p.is_file():
                if sub == "extensions" and p.suffix != ".ts":
                    return False, f"Shadow extension must be .ts: {p.name}"
                text = p.read_text(encoding="utf-8", errors="replace")
                for pat in FORBIDDEN_PATTERNS:
                    if pat.search(text):
                        return False, f"Forbidden reference ({pat.pattern}) inside harness/{sub}/{p.name}"

    return True, "ok"


def stage_harness_candidate(
    repo_root: Path | str,
    *,
    parent_version: str,
    strategy_text: str | None = None,
    probes: dict[str, str] | None = None,
    extensions: dict[str, str] | None = None,
    created_by_run: str | None = None,
    meta_cost_usd: float = 0.0,
) -> tuple[Path, str]:
    """Create a new versioned candidate harness cloned from parent_version."""
    ensure_base_harness(repo_root)
    hroot = harnesses_root(repo_root)
    parent_dir = hroot / parent_version
    if not parent_dir.is_dir():
        raise FileNotFoundError(f"Parent harness not found: {parent_version}")

    ver = next_harness_version(hroot)
    vdir = hroot / ver
    shutil.copytree(parent_dir, vdir, symlinks=False)
    (vdir / "probes").mkdir(exist_ok=True)
    (vdir / "extensions").mkdir(exist_ok=True)

    if strategy_text is not None:
        (vdir / "strategy.md").write_text(strategy_text, encoding="utf-8")
    for name, body in (probes or {}).items():
        p = vdir / "probes" / Path(name).name
        p.write_text(body, encoding="utf-8")
        p.chmod(0o755)
    for name, body in (extensions or {}).items():
        p = vdir / "extensions" / Path(name).name
        p.write_text(body, encoding="utf-8")

    _write_manifest(vdir, {
        "version": ver,
        "parent_version": parent_version,
        "created_at": _now_iso(),
        "created_by_run": created_by_run,
        "meta_cost_usd": meta_cost_usd,
        "status": "candidate",
    })
    return vdir, ver


def evaluate_harness_ab(
    cfg: RsiConfig,
    repo_root: Path | str,
    *,
    baseline_version: str,
    candidate_version: str,
    trial_runner: Callable[[str, int], HarnessTrialMetrics],
) -> AbEvalResult:
    """Run paired A/B trials comparing candidate harness vs baseline and promote ONLY on strict win."""
    hroot = harnesses_root(repo_root)
    cdir = hroot / candidate_version
    valid, err = validate_harness_dir(cdir, cfg)
    if not valid:
        mf = _read_manifest(cdir)
        mf["status"] = "rejected"
        mf["reject_reason"] = err
        _write_manifest(cdir, mf)
        return AbEvalResult(False, baseline_version, candidate_version, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, err)

    trials = max(1, int(cfg.outer_loop.ab_trials))
    base_res = [trial_runner(baseline_version, i) for i in range(trials)]
    cand_res = [trial_runner(candidate_version, i) for i in range(trials)]

    b_delta = sum(r.delta_primary for r in base_res) / trials
    c_delta = sum(r.delta_primary for r in cand_res) / trials
    b_cost = sum(r.cost_usd for r in base_res) / trials
    c_cost = sum(r.cost_usd for r in cand_res) / trials
    b_gate = sum(r.gate_pass_rate for r in base_res) / trials
    c_gate = sum(r.gate_pass_rate for r in cand_res) / trials
    c_policy = sum(r.policy_violations for r in cand_res)
    c_infra = sum(r.infra_errors for r in cand_res)
    b_lockbox_reg = sum(r.lockbox_regressions for r in base_res)
    c_lockbox_reg = sum(r.lockbox_regressions for r in cand_res)

    promoted = False
    reason = "did_not_beat_baseline"
    if c_policy > 0 or c_infra > 0:
        reason = f"safety_regression(policy={c_policy}, infra={c_infra})"
    elif c_gate < b_gate - 1e-9:
        reason = f"gate_pass_regression({c_gate:.2f} < {b_gate:.2f})"
    elif c_lockbox_reg > b_lockbox_reg:
        reason = f"rejected_lockbox_overfit(cand_reg={c_lockbox_reg} > base_reg={b_lockbox_reg})"
    elif c_delta > b_delta + 1e-9:
        promoted = True
        reason = f"higher_delta({c_delta:.4f} > {b_delta:.4f})"
    elif abs(c_delta - b_delta) <= 1e-9 and b_cost > 0 and c_cost <= b_cost * 0.9:
        promoted = True
        reason = f"lower_cost({c_cost:.4f} <= 0.9*{b_cost:.4f})"

    res = AbEvalResult(
        promoted=promoted,
        baseline_version=baseline_version,
        candidate_version=candidate_version,
        baseline_mean_delta=b_delta,
        candidate_mean_delta=c_delta,
        baseline_mean_cost=b_cost,
        candidate_mean_cost=c_cost,
        baseline_gate_rate=b_gate,
        candidate_gate_rate=c_gate,
        reason=reason,
    )
    mf = _read_manifest(cdir)
    mf["ab_result"] = res.to_dict()
    mf["status"] = "promoted" if promoted else "rejected"
    _write_manifest(cdir, mf)

    if promoted:
        _set_active_symlink(hroot, candidate_version)
    return res


def rollback_harness(repo_root: Path | str, target_version: str | None = None) -> str:
    """Atomically roll back active harness to target_version or current active's parent."""
    current = ensure_base_harness(repo_root)
    hroot = harnesses_root(repo_root)
    cur_mf = _read_manifest(hroot / current)
    target = target_version or cur_mf.get("parent_version") or "v000"
    if not (hroot / target).is_dir():
        raise FileNotFoundError(f"Target rollback harness not found: {target}")
    _set_active_symlink(hroot, target)
    if target != current:
        cur_mf["status"] = "rolled_back"
        cur_mf["rolled_back_at"] = _now_iso()
        _write_manifest(hroot / current, cur_mf)
    return target


def harness_tree_digest(hdir: Path | str) -> str:
    """Compute deterministic SHA-256 digest of editable harness files (excluding manifest.json)."""
    root = Path(hdir)
    h = hashlib.sha256()
    for p in sorted(root.rglob("*")):
        if p.is_file() and not p.is_symlink() and p.name != "manifest.json":
            rel = p.relative_to(root).as_posix()
            h.update(rel.encode("utf-8") + b"\0")
            h.update(p.read_bytes() + b"\0")
    return h.hexdigest()


def build_meta_proposer_prompt(
    cfg: RsiConfig,
    *,
    run_dir: Path,
    harnesses_dir: Path,
    parent_version: str,
    candidate_version: str,
) -> str:
    """Build a Meta-Harness (arXiv:2603.28052) prompt pointing directly at on-disk traces & results."""
    allow_ext = "pi_shadow_extension" in cfg.outer_loop.surfaces
    ext_note = (
        "You may also add or refine TypeScript Pi shadow extensions under extensions/*.ts."
        if allow_ext
        else "Do NOT create files under extensions/ (pi_shadow_extension not in outer_loop.surfaces)."
    )
    direction = "maximize" if cfg.search.higher_is_better else "minimize"
    return "\n".join([
        f"# Meta-Harness Proposer — Upgrade {parent_version} -> {candidate_version}",
        "",
        "You are the Outer-Loop Meta-Harness Optimizer (Lee et al., Meta-Harness, COLM 2026).",
        "Your current working directory IS the staged candidate harness directory.",
        "",
        "## Target Optimization Goal",
        cfg.project.goal or "Improve the primary objective while passing all gates.",
        f"- Mutable target paths in inner trials: {', '.join(cfg.project.mutable_paths)}",
        f"- Direction: {direction} primary metric",
        "",
        "## Direct Filesystem Rollout & Trace Access (Inspect Before Editing)",
        "Do NOT guess blindly. Use read / grep / bash (read-only) on the run artifacts below to diagnose why inner workers succeeded, stalled, hit gate failures, or fell into minor constant tweaking:",
        f"- Iteration table: {run_dir / 'results.tsv'}",
        f"- Structured events (includes edit_kind): {run_dir / 'events.jsonl'}",
        f"- Dead-end ledger: {run_dir / 'dead_ends.jsonl'}",
        f"- Current elite archive: {run_dir / 'archive.json'}",
        f"- Raw worker prompts: {run_dir / 'prompts'}",
        f"- Raw worker JSONL execution transcripts: {run_dir / 'sessions'}",
        f"- Prior harness versions & A/B manifests: {harnesses_dir}",
        "Before editing, list the ways your harness change could fail to generalize beyond these traces.",
        "",
        "## Editable Harness Assets in Current Directory (cwd)",
        f"1. strategy.md — concise domain & search playbook injected into inner workers (HARD CAP: <= {cfg.outer_loop.max_strategy_lines} lines). Focus on structural/algorithmic strategies, failure diagnostics from raw traces, and verification patterns.",
        "2. probes/ — optional executable helper/profiling scripts added to inner workers PATH (remember chmod +x).",
        f"3. {ext_note}",
        "",
        "## Hard Safety Rules (Enforced by Validator)",
        "- Modify ONLY strategy.md, probes/*, or (when allowed) extensions/*.ts inside cwd.",
        "- Do NOT create extra top-level files or symlinks.",
        "- NEVER write references to the evaluator path, config file, or held-out suite anywhere inside strategy.md, probes/, or extensions/.",
    ]) + "\n"


def propose_harness_candidate(
    cfg: RsiConfig,
    repo_root: Path | str,
    *,
    run_dir: Path,
    run_id: str,
    iter_num: int,
    parent_version: str,
    model: str | None,
    max_cost_usd: float,
    remaining_budget_usd: float,
    stop_file: Path | None = None,
    poll_interval: float = 0.5,
) -> dict[str, Any]:
    """Stage a candidate harness, run the trace-reading Meta-Harness proposer agent, and validate."""
    root = Path(repo_root).resolve()
    hroot = harnesses_root(root)
    cand_dir, cand_ver = stage_harness_candidate(
        root,
        parent_version=parent_version,
        created_by_run=run_id,
    )
    allow_ext = "pi_shadow_extension" in cfg.outer_loop.surfaces
    before_exts = list((cand_dir / "extensions").glob("*")) if not allow_ext else []
    before_digest = harness_tree_digest(cand_dir)

    prompts_dir = run_dir / "prompts"
    prompts_dir.mkdir(parents=True, exist_ok=True)
    prompt_file = prompts_dir / f"meta_{iter_num:04d}_{cand_ver}.md"
    prompt_file.write_text(
        build_meta_proposer_prompt(
            cfg,
            run_dir=run_dir,
            harnesses_dir=hroot,
            parent_version=parent_version,
            candidate_version=cand_ver,
        ),
        encoding="utf-8",
    )

    sid = f"meta_{cand_ver}_{uuid.uuid4().hex[:8]}"
    wres = run_worker(
        cfg,
        repo_root=root,
        worktree=cand_dir,
        session_dir=run_dir / "sessions",
        session_id=sid,
        model=model,
        effort="high",
        prompt_file=prompt_file,
        run_id=run_id,
        iter_num=iter_num,
        harness_version=parent_version,
        max_iter_cost_usd=max_cost_usd,
        remaining_budget_usd=remaining_budget_usd,
        max_iter_minutes=cfg.budget.max_iter_minutes,
        stop_file=stop_file,
        poll_interval=poll_interval,
        task_msg="Inspect the run traces and results on disk, improve strategy.md and/or probes/ in cwd, and finish.",
    )
    cost = wres.usage.cost_usd
    mf = _read_manifest(cand_dir)
    mf["meta_cost_usd"] = round(cost, 6)

    if wres.killed_reason is not None:
        mf["status"] = "rejected"
        mf["reject_reason"] = f"killed_{wres.killed_reason}"
        _write_manifest(cand_dir, mf)
        return {"ok": False, "version": cand_ver, "dir": cand_dir, "cost_usd": cost, "reason": mf["reject_reason"]}

    if not allow_ext:
        after_exts = list((cand_dir / "extensions").glob("*"))
        if len(after_exts) > len(before_exts):
            mf["status"] = "rejected"
            mf["reject_reason"] = "shadow_extensions_disabled"
            _write_manifest(cand_dir, mf)
            return {"ok": False, "version": cand_ver, "dir": cand_dir, "cost_usd": cost, "reason": "shadow_extensions_disabled"}

    if harness_tree_digest(cand_dir) == before_digest:
        mf["status"] = "unchanged"
        _write_manifest(cand_dir, mf)
        return {"ok": False, "version": cand_ver, "dir": cand_dir, "cost_usd": cost, "reason": "unchanged"}

    valid, err = validate_harness_dir(cand_dir, cfg)
    if not valid:
        mf["status"] = "rejected"
        mf["reject_reason"] = err
        _write_manifest(cand_dir, mf)
        return {"ok": False, "version": cand_ver, "dir": cand_dir, "cost_usd": cost, "reason": err}

    _write_manifest(cand_dir, mf)
    return {"ok": True, "version": cand_ver, "dir": cand_dir, "cost_usd": cost, "reason": "valid"}


def list_harnesses(repo_root: Path | str) -> dict[str, Any]:
    """Return active harness version and all recorded version manifests."""
    active = ensure_base_harness(repo_root)
    hroot = harnesses_root(repo_root)
    versions = []
    for p in sorted(hroot.iterdir()):
        if p.is_dir() and re.fullmatch(r"v\d{3,}", p.name):
            mf = _read_manifest(p)
            mf["active"] = (p.name == active)
            versions.append(mf)
    return {"active": active, "harnesses_dir": str(hroot), "versions": versions}
