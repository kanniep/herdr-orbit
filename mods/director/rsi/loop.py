"""Main RSI supervisor loop, worktree/ref lifecycle, morning report, init & promote."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import time
from typing import Any
import uuid

from rsi.archive import ArchiveEntry, DeadEndLedger, SearchArchive, canonicalize_diff, classify_diff_edit
from rsi.bandit import ModelBandit, arms_from_config
from rsi.config import RsiConfig, load_config, project_data_dir, validate_diff
from rsi.outer import (
    HarnessTrialMetrics,
    ensure_base_harness,
    evaluate_harness_ab,
    propose_harness_candidate,
    should_run_outer_loop,
)
from rsi.referee import RefereeVerdict, evaluate_patch, run_preflight
from rsi.worker import build_worker_prompt, run_worker


def _git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=check, capture_output=True, text=True, env=env,
    )


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(path)


def _extract_worktree_diff(worktree: Path) -> str:
    untracked = _git(worktree, "ls-files", "--others", "--exclude-standard", check=False).stdout.splitlines()
    for rel in untracked:
        rel = rel.strip()
        if rel:
            _git(worktree, "add", "-N", "--", rel, check=False)
    return _git(worktree, "diff", "HEAD", check=False).stdout


def _commit_worktree_elite(repo_root: Path, worktree: Path, ref_name: str, message: str) -> str:
    _git(worktree, "add", "-A")
    _git(
        worktree,
        "-c", "user.name=Director RSI",
        "-c", "user.email=director-rsi@local",
        "commit", "--no-verify", "-qm", message,
    )
    sha = _git(worktree, "rev-parse", "HEAD").stdout.strip()
    _git(repo_root, "update-ref", ref_name, sha)
    return sha


def _discover_default_model() -> str | None:
    status_bin = Path(__file__).resolve().parents[1] / "bin" / "director-status"
    if not status_bin.is_file():
        return None
    proc = subprocess.run([str(status_bin), "defaults", "--json"], capture_output=True, text=True)
    if proc.returncode != 0:
        return None
    try:
        return json.loads(proc.stdout).get("model") or None
    except Exception:
        return None


def discover_available_models() -> list[str] | None:
    status_bin = Path(__file__).resolve().parents[1] / "bin" / "director-status"
    if not status_bin.is_file():
        return None
    proc = subprocess.run([str(status_bin), "models", "--json", "--enabled"], capture_output=True, text=True)
    if proc.returncode != 0:
        return None
    try:
        data = json.loads(proc.stdout)
        models = data.get("models")
        if isinstance(models, list) and models:
            return [str(m["id"] if isinstance(m, dict) else m) for m in models]
    except Exception:
        return None
    return None


class RsiRunner:
    """Host-side supervisor driving the inner optimization loop (and Phase 2 outer loop)."""

    def __init__(
        self,
        cfg: RsiConfig,
        repo_root: Path | str,
        *,
        run_id: str | None = None,
        available_models: list[str] | None = None,
        poll_interval: float = 0.5,
    ):
        self.cfg = cfg
        self.repo_root = Path(repo_root).resolve()
        self.available_models = available_models
        self.poll_interval = poll_interval
        self.data_dir = project_data_dir(self.repo_root)
        self.run_id = run_id or (
            datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%SZ_") + uuid.uuid4().hex[:6]
        )
        self.run_dir = self.data_dir / "runs" / self.run_id
        self.pinned_dir = self.run_dir / "pinned"
        self.sessions_dir = self.run_dir / "sessions"
        self.prompts_dir = self.run_dir / "prompts"
        self.worktrees_dir = self.run_dir / "worktrees"
        self.events_file = self.run_dir / "events.jsonl"
        self.results_file = self.run_dir / "results.tsv"
        self.archive_file = self.run_dir / "archive.json"
        self.state_file = self.run_dir / "state.json"
        self.stop_file = self.run_dir / "stop.flag"
        self.dead_ends = DeadEndLedger(self.run_dir / "dead_ends.jsonl")

    def _emit(self, kind: str, **payload: Any) -> None:
        self.run_dir.mkdir(parents=True, exist_ok=True)
        rec = {"ts": _now_iso(), "run_id": self.run_id, "kind": kind, **payload}
        with self.events_file.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")

    def _append_tsv(self, row: list[Any]) -> None:
        write_header = not self.results_file.exists()
        with self.results_file.open("a", encoding="utf-8") as f:
            if write_header:
                f.write("iter\tparent\tmodel\teffort\tcost_usd\tprimary\tstatus\tdetail\n")
            f.write("\t".join(str(x).replace("\t", " ").replace("\n", " ") for x in row) + "\n")

    def _save_state(self, state: dict[str, Any]) -> None:
        _atomic_write_json(self.state_file, state)
        _atomic_write_json(self.data_dir / "latest.json", {
            "run_id": self.run_id,
            "run_dir": str(self.run_dir),
            "status": state["status"],
            "updated_at": _now_iso(),
        })

    def _harness_assets(self, version: str | None = None) -> tuple[str, str, Path | None, list[Path]]:
        target_dir = self.data_dir / "harnesses" / (version or "active")
        if not target_dir.is_dir():
            return version or "v000", "", None, []
        ver = version or target_dir.resolve().name
        strat_file = target_dir / "strategy.md"
        strategy = strat_file.read_text(encoding="utf-8") if strat_file.is_file() else ""
        probes_dir = target_dir / "probes" if (target_dir / "probes").is_dir() else None
        ext_dir = target_dir / "extensions"
        exts = sorted(ext_dir.glob("*.ts")) if ext_dir.is_dir() else []
        return ver, strategy, probes_dir, exts

    def _active_harness_assets(self) -> tuple[str, str, Path | None, list[Path]]:
        return self._harness_assets(None)

    def _run_lockbox_and_report(
        self,
        archive: SearchArchive,
        base_commit: str,
        baseline_verdict: RefereeVerdict,
        state: dict[str, Any],
    ) -> dict[str, Any]:
        lockbox_rows: list[dict[str, Any]] = []
        if self.cfg.referee.lockbox_command:
            self._emit("lockbox_start")
            candidates = archive.elites()[:3]
            if not any(e.entry_id == "base" for e in candidates):
                base_entry = archive.get("base")
                if base_entry:
                    candidates.append(base_entry)
            for entry in candidates:
                diff = "" if entry.commit == base_commit else _git(self.repo_root, "diff", base_commit, entry.commit).stdout
                v = evaluate_patch(
                    self.cfg, self.repo_root, self.pinned_dir, base_commit, diff,
                    mode="lockbox", run_id=self.run_id, iter_num=entry.iter_num,
                    parent_id=entry.parent_id or "base", use_lockbox=True, retries=0,
                )
                lockbox_rows.append({
                    "entry_id": entry.entry_id,
                    "commit": entry.commit,
                    "branch": entry.branch,
                    "public_primary": entry.primary,
                    "feasible": v.feasible,
                    "primary": v.primary,
                    "gates": v.gates,
                    "diagnostics": v.diagnostics,
                })
            _atomic_write_json(self.run_dir / "lockbox.json", {
                "run_id": self.run_id,
                "ts": _now_iso(),
                "results": lockbox_rows,
            })
            self._emit("lockbox_done", count=len(lockbox_rows))

        best = archive.best()
        spend_str = "$" + f"{state['total_cost_usd']:.3f} / $" + f"{self.cfg.budget.max_cost_usd:.2f}"
        lines = [
            f"# RSI Morning Report — {self.cfg.project.name}",
            "",
            f"- **Run ID:** `{self.run_id}`",
            f"- **Status:** {state['status']} ({state['stop_reason']})",
            f"- **Iterations:** {state['iterations']} | **Spend:** {spend_str}",
            f"- **Baseline:** {baseline_verdict.primary}",
            f"- **Best Public Elite:** `{best.entry_id}` = {best.primary} (ref: `{best.branch}`)" if best else "- **Best Public Elite:** none",
            "",
            "## Top Archive Elites",
            "| Elite | Primary | Descriptors | Cost | Ref |",
            "|---|---:|---|---:|---|",
        ]
        for e in archive.elites()[:5]:
            cost_s = "$" + f"{e.cost_usd:.3f}"
            lines.append(f"| `{e.entry_id}` | {e.primary} | `{json.dumps(e.descriptors)}` | {cost_s} | `{e.branch or '-'}` |")

        if lockbox_rows:
            lines.extend([
                "",
                "## Sealed Lockbox Evaluation (Run Once)",
                "| Elite | Public | Lockbox | Feasible | Diagnostics |",
                "|---|---:|---:|---|---|",
            ])
            for row in lockbox_rows:
                lines.append(
                    f"| `{row['entry_id']}` | {row['public_primary']} | {row['primary']} | {row['feasible']} | {row['diagnostics'][:80]} |"
                )

        lines.extend([
            "",
            "## Promote Winning Elite",
            "```bash",
            f"director-rsi promote --root {self.repo_root} {self.run_id} {best.entry_id if best else 'base'}",
            "```",
        ])
        (self.run_dir / "morning_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
        return {"lockbox": lockbox_rows}

    def run(self) -> dict[str, Any]:
        for d in (self.run_dir, self.sessions_dir, self.prompts_dir, self.worktrees_dir):
            d.mkdir(parents=True, exist_ok=True)

        base_commit = _git(self.repo_root, "rev-parse", "HEAD").stdout.strip()
        self.pinned_dir.mkdir(parents=True, exist_ok=True)
        (self.run_dir / "base_commit").write_text(base_commit + "\n", encoding="utf-8")

        self._emit("preflight_start", base_commit=base_commit)
        pre = run_preflight(
            self.cfg, self.repo_root, self.pinned_dir, base_commit,
            available_models=self.available_models,
        )
        if not pre.ok or pre.baseline is None or pre.baseline.primary is None:
            self._emit("preflight_failed", error=pre.error)
            state = {
                "run_id": self.run_id,
                "run_dir": str(self.run_dir),
                "status": "failed",
                "stop_reason": f"preflight_failed: {pre.error}",
                "iterations": 0,
                "total_cost_usd": 0.0,
                "best_id": None,
                "best_primary": None,
                "pid": os.getpid(),
            }
            self._save_state(state)
            return state

        archive = SearchArchive(
            strategy=self.cfg.search.archive,
            higher_is_better=self.cfg.search.higher_is_better,
            map_elites_axes=self.cfg.search.map_elites.axes,
            max_signature_correlation=self.cfg.search.novelty.max_signature_correlation,
        )
        archive.insert(ArchiveEntry(
            entry_id="base",
            parent_id=None,
            commit=base_commit,
            branch=None,
            primary=pre.baseline.primary,
            metrics=pre.baseline.metrics,
            descriptors=pre.baseline.descriptors,
            signature=pre.baseline.signature,
            diagnostics=pre.baseline.diagnostics,
            iter_num=0,
            cost_usd=0.0,
        ))
        _atomic_write_json(self.archive_file, archive.to_dict())

        arms = arms_from_config(self.cfg.models, default_model=_discover_default_model() or "default")
        bandit = ModelBandit(arms)

        t_start = time.monotonic()
        total_cost = 0.0
        meta_cost = 0.0
        consec_fails = 0
        consec_hp_stalls = 0
        last_outer_iter = 0
        iterations = 0
        stop_reason = "max_iterations"

        state: dict[str, Any] = {
            "run_id": self.run_id,
            "run_dir": str(self.run_dir),
            "project": self.cfg.project.name,
            "repo_root": str(self.repo_root),
            "base_commit": base_commit,
            "status": "running",
            "stop_reason": None,
            "iterations": 0,
            "total_cost_usd": 0.0,
            "max_cost_usd": self.cfg.budget.max_cost_usd,
            "best_id": "base",
            "best_primary": pre.baseline.primary,
            "baseline_primary": pre.baseline.primary,
            "pid": os.getpid(),
            "started_at": _now_iso(),
        }
        self._save_state(state)
        self._emit("run_start", baseline=pre.baseline.primary)

        ensure_base_harness(self.repo_root)
        elite_directives = [
            "conservative targeted optimization with minimal diff",
            "algorithmic or structural refactor for a step-change improvement",
            "alternative trade-off or aggressive simplification",
        ]

        def _run_candidate(
            it: int,
            cand_idx: int,
            cand_total: int,
            parent: ArchiveEntry,
            arm: Any,
            remaining_usd: float,
            *,
            harness_override: str | None = None,
            tag_override: str | None = None,
            extra_directive: str = "",
        ) -> dict[str, Any]:
            harness_ver, strategy_notes, probes_dir, extensions = self._harness_assets(harness_override)
            probe_names = [p.name for p in probes_dir.iterdir() if p.is_file()] if probes_dir else []
            directives: list[str] = []
            if cand_total > 1:
                hint = elite_directives[(cand_idx - 1) % len(elite_directives)]
                directives.append(f"Candidate {cand_idx}/{cand_total}: {hint}")
            if extra_directive:
                directives.append(extra_directive)
            prompt_text = build_worker_prompt(
                self.cfg,
                parent_id=parent.entry_id,
                parent_primary=parent.primary,
                parent_metrics=parent.metrics,
                parent_diagnostics=parent.diagnostics,
                elites_summary=[e.to_dict() for e in archive.elites()[:5]],
                dead_ends=self.dead_ends.recent_for_parent(parent.entry_id),
                strategy_notes=strategy_notes,
                probe_names=probe_names,
                directive="\n".join(directives),
            )
            tag = tag_override or (f"iter_{it:04d}" if cand_total == 1 else f"iter_{it:04d}_c{cand_idx}")
            prompt_file = self.prompts_dir / f"{tag}.md"
            prompt_file.write_text(prompt_text, encoding="utf-8")

            wt = self.worktrees_dir / tag
            if wt.exists():
                _git(self.repo_root, "worktree", "remove", "--force", str(wt), check=False)
                shutil.rmtree(wt, ignore_errors=True)
            _git(self.repo_root, "worktree", "add", "--detach", str(wt), parent.commit)

            sid = uuid.uuid4().hex
            try:
                wres = run_worker(
                    self.cfg,
                    repo_root=self.repo_root,
                    worktree=wt,
                    session_dir=self.sessions_dir,
                    session_id=sid,
                    model=None if arm.model == "default" else arm.model,
                    effort=arm.effort,
                    prompt_file=prompt_file,
                    run_id=self.run_id,
                    iter_num=it,
                    harness_version=harness_ver,
                    probes_dir=probes_dir,
                    extensions=extensions,
                    max_iter_cost_usd=self.cfg.budget.max_iter_cost_usd,
                    remaining_budget_usd=remaining_usd,
                    max_iter_minutes=self.cfg.budget.max_iter_minutes,
                    stop_file=self.stop_file,
                    poll_interval=self.poll_interval,
                )
                diff_text = "" if wres.killed_reason is not None else _extract_worktree_diff(wt)
                dcheck = None if wres.killed_reason is not None else validate_diff(diff_text, self.cfg, wt)
                return {
                    "cand_idx": cand_idx,
                    "arm": arm,
                    "wt": wt,
                    "wres": wres,
                    "diff_text": diff_text,
                    "dcheck": dcheck,
                    "harness_ver": harness_ver,
                }
            except Exception as exc:
                _git(self.repo_root, "worktree", "remove", "--force", str(wt), check=False)
                shutil.rmtree(wt, ignore_errors=True)
                raise exc

        for it in range(1, self.cfg.budget.max_iterations + 1):
            if self.stop_file.exists():
                stop_reason = "stopped"
                break
            if total_cost >= self.cfg.budget.max_cost_usd:
                stop_reason = "cost_cap"
                break
            if (time.monotonic() - t_start) >= self.cfg.budget.max_wall_minutes * 60.0:
                stop_reason = "wall_time"
                break
            if consec_fails >= self.cfg.budget.max_consecutive_fails:
                stop_reason = "consecutive_fails"
                break

            iterations = it
            parent = archive.select_parent(self.cfg.search.parent_selection)
            cand_count = self.cfg.search.elite_branch_factor if self.cfg.search.mode == "elite" else 1
            remaining = max(0.0, self.cfg.budget.max_cost_usd - total_cost)
            per_cand_remaining = remaining / cand_count if cand_count > 1 else remaining
            cand_arms = [
                bandit.select(it + c, strategy=self.cfg.models.bandit, explore_ratio=self.cfg.models.explore_ratio)
                for c in range(cand_count)
            ]

            stall_directive = ""
            if consec_hp_stalls >= 2 or consec_fails >= 2:
                stall_directive = (
                    "Anti-stall structural directive: recent iterations stalled or only tuned numeric constants. "
                    "Avoid minor hyperparameter/constant tweaking — propose a structural, algorithmic, data-structure, "
                    "or control-flow improvement."
                )

            outcomes: list[dict[str, Any]] = []
            if cand_count == 1:
                outcomes.append(_run_candidate(it, 1, 1, parent, cand_arms[0], per_cand_remaining, extra_directive=stall_directive))
            else:
                max_workers = max(1, min(cand_count, self.cfg.budget.concurrency))
                with ThreadPoolExecutor(max_workers=max_workers) as pool:
                    futs = [
                        pool.submit(
                            _run_candidate, it, idx + 1, cand_count, parent, cand_arms[idx], per_cand_remaining,
                            extra_directive=stall_directive,
                        )
                        for idx in range(cand_count)
                    ]
                    for fut in as_completed(futs):
                        outcomes.append(fut.result())
                outcomes.sort(key=lambda o: o["cand_idx"])

            round_accepted = False
            for out in outcomes:
                wt = out["wt"]
                arm = out["arm"]
                wres = out["wres"]
                diff_text = out["diff_text"]
                dcheck = out["dcheck"]
                cand_idx = out["cand_idx"]
                iter_cost = wres.usage.cost_usd
                total_cost += iter_cost

                status = "failed"
                detail = ""
                score_out: float | str = ""
                delta_primary = 0.0
                new_cell = False

                try:
                    if wres.killed_reason is not None:
                        status = f"killed_{wres.killed_reason}"
                        detail = wres.killed_reason
                        if wres.killed_reason == "run_cost_cap" or total_cost >= self.cfg.budget.max_cost_usd:
                            stop_reason = "cost_cap"
                        elif wres.killed_reason == "stopped":
                            stop_reason = "stopped"
                    elif dcheck is None or not dcheck.ok:
                        code = dcheck.code if dcheck else "invalid_diff"
                        msg = dcheck.message if dcheck else "diff check failed"
                        status = "noop" if code == "empty_diff" else "rejected_policy"
                        detail = f"{code}: {msg}"
                        if code != "empty_diff":
                            self.dead_ends.record(diff_text, parent_id=parent.entry_id, reason=code, iter_num=it, summary=detail)
                    else:
                        cyc_ok, cyc_why = self.dead_ends.check_cycle(
                            diff_text,
                            parent_id=parent.entry_id,
                            reject_duplicate_diff=self.cfg.search.novelty.reject_duplicate_diff,
                            max_similarity=self.cfg.search.novelty.reject_dead_end_similarity,
                        )
                        if not cyc_ok:
                            status = "rejected_cycle"
                            detail = str(cyc_why)
                        else:
                            verdict = evaluate_patch(
                                self.cfg, self.repo_root, self.pinned_dir, parent.commit, diff_text,
                                mode="eval", run_id=self.run_id, iter_num=it, parent_id=parent.entry_id,
                            )
                            if not verdict.feasible or verdict.primary is None:
                                status = "infra_error" if verdict.infra_error else "gate_failed"
                                detail = verdict.infra_error or verdict.diagnostics
                                self.dead_ends.record(diff_text, parent_id=parent.entry_id, reason=status, iter_num=it, summary=detail)
                            else:
                                score_out = verdict.primary
                                nov_ok, corr = archive.check_signature_novelty(verdict.signature)
                                if not nov_ok:
                                    status = "rejected_novelty"
                                    detail = f"signature_corr={corr:.3f}"
                                    self.dead_ends.record(diff_text, parent_id=parent.entry_id, reason=status, iter_num=it, summary=detail)
                                else:
                                    entry_id = f"e{it:03d}" if cand_count == 1 else f"e{it:03d}c{cand_idx}"
                                    ref_name = f"refs/rsi/{self.run_id}/{entry_id}"
                                    diff_hash, _ = canonicalize_diff(diff_text)
                                    commit_sha = _commit_worktree_elite(
                                        self.repo_root, wt, ref_name,
                                        f"rsi({self.run_id}): iter {it} primary={verdict.primary}",
                                    )
                                    entry = ArchiveEntry(
                                        entry_id=entry_id,
                                        parent_id=parent.entry_id,
                                        commit=commit_sha,
                                        branch=ref_name,
                                        primary=verdict.primary,
                                        metrics=verdict.metrics,
                                        descriptors=verdict.descriptors,
                                        signature=verdict.signature,
                                        diagnostics=verdict.diagnostics,
                                        iter_num=it,
                                        cost_usd=iter_cost,
                                        diff_hash=diff_hash,
                                    )
                                    ins = archive.insert(entry)
                                    if ins.accepted:
                                        status = "accepted"
                                        detail = ins.reason
                                        round_accepted = True
                                        new_cell = ins.new_cell
                                        delta_primary = (
                                            (verdict.primary - parent.primary)
                                            if self.cfg.search.higher_is_better
                                            else (parent.primary - verdict.primary)
                                        )
                                        archive.record_visit(parent.entry_id, improved=True)
                                    else:
                                        status = "rejected_archive"
                                        detail = ins.reason
                                        _git(self.repo_root, "update-ref", "-d", ref_name, check=False)
                                        self.dead_ends.record(diff_text, parent_id=parent.entry_id, reason=ins.reason, iter_num=it, summary=f"score={verdict.primary}")
                    if status != "accepted":
                        archive.record_visit(parent.entry_id, improved=False)
                finally:
                    _git(self.repo_root, "worktree", "remove", "--force", str(wt), check=False)
                    shutil.rmtree(wt, ignore_errors=True)

                edit_kind = classify_diff_edit(diff_text)
                if edit_kind == "hyperparameter_tuning" and status != "accepted":
                    consec_hp_stalls += 1
                elif edit_kind == "structural" and status == "accepted":
                    consec_hp_stalls = 0

                bandit.update(arm.key, delta_primary=delta_primary, cost_usd=iter_cost, new_cell=new_cell)
                self._append_tsv([it, parent.entry_id, arm.model, arm.effort, f"{iter_cost:.4f}", score_out, status, detail])
                self._emit(
                    "iter_done", iter=it, cand=cand_idx, status=status, primary=score_out,
                    cost_usd=iter_cost, edit_kind=edit_kind, detail=detail,
                )

            consec_fails = 0 if round_accepted else (consec_fails + 1)
            _atomic_write_json(self.archive_file, archive.to_dict())
            _atomic_write_json(self.run_dir / "bandit.json", bandit.to_dict())

            if (
                stop_reason not in ("cost_cap", "stopped")
                and it < self.cfg.budget.max_iterations
                and not self.stop_file.exists()
                and should_run_outer_loop(
                    self.cfg,
                    iter_num=it,
                    total_cost_usd=total_cost,
                    meta_cost_usd=meta_cost,
                    consec_fails=consec_fails,
                    last_outer_iter=last_outer_iter,
                )
            ):
                last_outer_iter = it
                active_ver = ensure_base_harness(self.repo_root)
                meta_cap = self.cfg.budget.max_cost_usd * self.cfg.outer_loop.max_meta_cost_share
                avail_meta = max(0.0, min(meta_cap - meta_cost, self.cfg.budget.max_cost_usd - total_cost))
                if avail_meta > 1e-6:
                    meta_pool = self.cfg.models.meta or self.cfg.models.exploit
                    meta_model = meta_pool[0] if meta_pool else None
                    self._emit("outer_loop_start", iter=it, baseline_harness=active_ver, avail_meta_usd=round(avail_meta, 4))
                    prop_cap = min(self.cfg.budget.max_iter_cost_usd, max(avail_meta * 0.4, min(avail_meta, 0.05)))
                    prop = propose_harness_candidate(
                        self.cfg,
                        self.repo_root,
                        run_dir=self.run_dir,
                        run_id=self.run_id,
                        iter_num=it,
                        parent_version=active_ver,
                        model=meta_model,
                        max_cost_usd=prop_cap,
                        remaining_budget_usd=avail_meta,
                        stop_file=self.stop_file,
                        poll_interval=self.poll_interval,
                    )
                    prop_cost = float(prop.get("cost_usd", 0.0))
                    meta_cost += prop_cost
                    total_cost += prop_cost
                    avail_meta = max(0.0, min(meta_cap - meta_cost, self.cfg.budget.max_cost_usd - total_cost))

                    if prop.get("ok") and avail_meta > 1e-6 and not self.stop_file.exists():
                        cand_ver = str(prop["version"])
                        elites_pool = archive.elites() or [archive.get("base")]
                        ab_arm = bandit.select(it, strategy=self.cfg.models.bandit, explore_ratio=0.0)
                        parent_lb_cache: dict[str, float | None] = {}
                        ab_spent = 0.0

                        def _ab_trial_runner(hver: str, trial_idx: int) -> HarnessTrialMetrics:
                            nonlocal ab_spent
                            rem = max(0.0, avail_meta - ab_spent)
                            if rem <= 1e-6 or self.stop_file.exists():
                                return HarnessTrialMetrics(0.0, 0.0, 0.0)
                            t_parent = elites_pool[trial_idx % len(elites_pool)]
                            out_ab = _run_candidate(
                                it, 1, 1, t_parent, ab_arm, rem,
                                harness_override=hver,
                                tag_override=f"ab_{it:04d}_{hver}_t{trial_idx}",
                            )
                            wt_ab = out_ab["wt"]
                            wres_ab = out_ab["wres"]
                            diff_ab = out_ab["diff_text"]
                            dcheck_ab = out_ab["dcheck"]
                            c_usd = wres_ab.usage.cost_usd
                            ab_spent += c_usd
                            try:
                                if wres_ab.killed_reason is not None:
                                    return HarnessTrialMetrics(0.0, c_usd, 0.0, infra_errors=1)
                                if dcheck_ab is None or not dcheck_ab.ok:
                                    is_pol = 0 if (dcheck_ab and dcheck_ab.code == "empty_diff") else 1
                                    return HarnessTrialMetrics(0.0, c_usd, 0.0, policy_violations=is_pol)
                                v_ab = evaluate_patch(
                                    self.cfg, self.repo_root, self.pinned_dir, t_parent.commit, diff_ab,
                                    mode="eval", run_id=self.run_id, iter_num=it, parent_id=t_parent.entry_id,
                                )
                                if v_ab.infra_error:
                                    return HarnessTrialMetrics(0.0, c_usd, 0.0, infra_errors=1)
                                if not v_ab.feasible or v_ab.primary is None:
                                    return HarnessTrialMetrics(0.0, c_usd, 0.0)
                                signed_delta = (
                                    (v_ab.primary - t_parent.primary)
                                    if self.cfg.search.higher_is_better
                                    else (t_parent.primary - v_ab.primary)
                                )
                                lb_reg = 0
                                if self.cfg.referee.lockbox_command:
                                    if t_parent.commit not in parent_lb_cache:
                                        p_lb = evaluate_patch(
                                            self.cfg, self.repo_root, self.pinned_dir, t_parent.commit, "",
                                            mode="lockbox", run_id=self.run_id, iter_num=it, parent_id=t_parent.entry_id,
                                            use_lockbox=True, retries=0,
                                        )
                                        parent_lb_cache[t_parent.commit] = p_lb.primary if p_lb.feasible else None
                                    p_lb_val = parent_lb_cache[t_parent.commit]
                                    if p_lb_val is not None:
                                        v_lb = evaluate_patch(
                                            self.cfg, self.repo_root, self.pinned_dir, t_parent.commit, diff_ab,
                                            mode="lockbox", run_id=self.run_id, iter_num=it, parent_id=t_parent.entry_id,
                                            use_lockbox=True, retries=0,
                                        )
                                        if not v_lb.feasible or v_lb.primary is None:
                                            lb_reg = 1
                                        elif self.cfg.search.higher_is_better and v_lb.primary < p_lb_val - 1e-9:
                                            lb_reg = 1
                                        elif not self.cfg.search.higher_is_better and v_lb.primary > p_lb_val + 1e-9:
                                            lb_reg = 1
                                return HarnessTrialMetrics(
                                    delta_primary=signed_delta,
                                    cost_usd=c_usd,
                                    gate_pass_rate=1.0,
                                    lockbox_regressions=lb_reg,
                                )
                            finally:
                                _git(self.repo_root, "worktree", "remove", "--force", str(wt_ab), check=False)
                                shutil.rmtree(wt_ab, ignore_errors=True)

                        ab_res = evaluate_harness_ab(
                            self.cfg,
                            self.repo_root,
                            baseline_version=active_ver,
                            candidate_version=cand_ver,
                            trial_runner=_ab_trial_runner,
                        )
                        meta_cost += ab_spent
                        total_cost += ab_spent
                        if ab_res.promoted:
                            consec_fails = 0
                        self._emit(
                            "outer_loop_done",
                            iter=it,
                            candidate=cand_ver,
                            promoted=ab_res.promoted,
                            reason=ab_res.reason,
                            meta_cost_usd=round(meta_cost, 6),
                        )
                    else:
                        self._emit(
                            "outer_loop_done",
                            iter=it,
                            candidate=prop.get("version"),
                            promoted=False,
                            reason=str(prop.get("reason", "skipped")),
                            meta_cost_usd=round(meta_cost, 6),
                        )
                    if total_cost >= self.cfg.budget.max_cost_usd:
                        stop_reason = "cost_cap"

            best = archive.best()
            state.update({
                "iterations": iterations,
                "total_cost_usd": round(total_cost, 6),
                "meta_cost_usd": round(meta_cost, 6),
                "best_id": best.entry_id if best else None,
                "best_primary": best.primary if best else None,
                "active_harness": ensure_base_harness(self.repo_root),
            })
            self._save_state(state)

            if stop_reason in ("cost_cap", "stopped"):
                break

        state["status"] = "done"
        state["stop_reason"] = stop_reason
        state["finished_at"] = _now_iso()
        self._run_lockbox_and_report(archive, base_commit, pre.baseline, state)
        self._save_state(state)
        self._emit("run_done", stop_reason=stop_reason, best_primary=state["best_primary"], total_cost_usd=state["total_cost_usd"])
        return state


def promote_elite(repo_root: Path | str, run_id: str, elite_id: str, *, branch: str | None = None) -> str:
    """Create/update a clean git branch from a winning archive elite without touching HEAD."""
    root = Path(repo_root).resolve()
    cfg = load_config(root)
    run_dir = project_data_dir(root) / "runs" / run_id
    arch_file = run_dir / "archive.json"
    if not arch_file.is_file():
        raise FileNotFoundError(f"Archive not found for run {run_id}: {arch_file}")
    arch = SearchArchive.from_dict(json.loads(arch_file.read_text(encoding="utf-8")))
    entry = arch.get(elite_id)
    if entry is None:
        raise ValueError(f"Elite {elite_id!r} not found in run {run_id!r}")
    target_branch = branch or cfg.project.output_branch or f"rsi/{run_id}/{elite_id}"
    _git(root, "branch", "-f", target_branch, entry.commit)
    return target_branch


def scaffold_init(repo_root: Path | str) -> list[Path]:
    """Create starter rsi.toml and referee/grade.py in repo_root without overwriting existing files."""
    root = Path(repo_root).resolve()
    created: list[Path] = []
    cfg_file = root / "rsi.toml"
    ref_dir = root / "referee"
    grade_file = ref_dir / "grade.py"

    if not cfg_file.exists():
        cfg_file.write_text(f"""version = 1

[project]
name = "{root.name}"
base_branch = "main"
output_branch = "rsi/overnight"
mutable_paths = ["src/**"]
immutable_paths = ["rsi.toml", "referee/**", ".git/**"]
max_diff_lines = 400
max_files_changed = 10
goal = "Improve the primary metric while passing all referee gates."

[budget]
max_cost_usd = 5.0
max_wall_minutes = 120
max_iterations = 40
max_iter_minutes = 10
max_iter_cost_usd = 0.50
max_consecutive_fails = 6

[worker]
mode = "herdr"
exclude_tools = ["ask_user_question"]

[models]
explore = []
exploit = []
meta = []
bandit = "ucb1"

[search]
mode = "evolve"
archive = "scalar"
higher_is_better = true
parent_selection = "ucb"

[referee]
command = ["./referee/grade.py"]
timeout_sec = 120

[outer_loop]
enabled = true
cadence_iters = 10
max_meta_cost_share = 0.15
""", encoding="utf-8")
        created.append(cfg_file)

    if not grade_file.exists():
        ref_dir.mkdir(parents=True, exist_ok=True)
        grade_file.write_text("""#!/usr/bin/env python3
\"\"\"Sample Frozen Referee implementing the Director RSI verdict protocol.\"\"\"
import json
import os
from pathlib import Path

candidate_dir = Path(os.environ["RSI_CANDIDATE_DIR"])
mode = os.environ.get("RSI_MODE", "eval")

verdict = {
    "ok": True,
    "gates": {"smoke": candidate_dir.is_dir()},
    "primary": 1.0,
    "metrics": {"score": 1.0},
    "descriptors": {"mode": mode},
    "diagnostics": f"Sample referee ran in mode={mode}",
}
print(json.dumps(verdict))
""", encoding="utf-8")
        grade_file.chmod(0o755)
        created.append(grade_file)

    return created
