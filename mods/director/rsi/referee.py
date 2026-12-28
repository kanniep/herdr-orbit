"""Isolated Referee sandbox, verdict parser, preflight checks, and sealed Lockbox runner."""
from __future__ import annotations

from dataclasses import dataclass, field
import io
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import time
from typing import Any

from rsi.config import (
    LintFinding,
    RsiConfig,
    lint_config,
    pin_run_inputs,
    validate_diff,
    verify_pin,
)


MAX_DIAGNOSTICS_CHARS = 1500
_TRUNC_SUFFIX = "…[truncated]"


class RefereeError(RuntimeError):
    """Raised when referee setup, pin integrity, policy check, or verdict format fails."""


@dataclass(frozen=True)
class RefereeVerdict:
    ok: bool
    feasible: bool
    gates: dict[str, bool] = field(default_factory=dict)
    primary: float | None = None
    metrics: dict[str, float] = field(default_factory=dict)
    descriptors: dict[str, str] = field(default_factory=dict)
    signature: list[float] | None = None
    diagnostics: str = ""
    infra_error: str | None = None
    elapsed_sec: float = 0.0
    stderr: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "feasible": self.feasible,
            "gates": dict(self.gates),
            "primary": self.primary,
            "metrics": dict(self.metrics),
            "descriptors": dict(self.descriptors),
            "signature": list(self.signature) if self.signature is not None else None,
            "diagnostics": self.diagnostics,
            "infra_error": self.infra_error,
            "elapsed_sec": round(self.elapsed_sec, 3),
        }


@dataclass(frozen=True)
class PreflightReport:
    ok: bool
    findings: list[LintFinding]
    baseline: RefereeVerdict | None = None
    oracle: RefereeVerdict | None = None
    tamper_rejected: bool = False
    error: str | None = None


def _finite_float(val: Any, label: str) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise RefereeError(f"{label} must be a finite number (got {val!r})")
    f = float(val)
    if not math.isfinite(f):
        raise RefereeError(f"{label} must be finite (got {val!r})")
    return f


def _truncate_diag(text: str) -> str:
    if len(text) <= MAX_DIAGNOSTICS_CHARS:
        return text
    return text[: MAX_DIAGNOSTICS_CHARS - len(_TRUNC_SUFFIX)] + _TRUNC_SUFFIX


def parse_verdict(stdout: str, *, stderr: str = "", elapsed_sec: float = 0.0) -> RefereeVerdict:
    """Parse the standardized Referee JSON verdict from stdout."""
    stripped = (stdout or "").strip()
    if not stripped:
        raise RefereeError("Referee produced empty stdout")

    data = None
    # Try whole stdout first (pretty-printed JSON), else last non-empty JSON line
    try:
        data = json.loads(stripped)
    except json.JSONDecodeError:
        lines = [ln.strip() for ln in stripped.splitlines() if ln.strip()]
        for ln in reversed(lines):
            if ln.startswith("{") and ln.endswith("}"):
                try:
                    data = json.loads(ln)
                    break
                except json.JSONDecodeError:
                    continue
    if not isinstance(data, dict):
        raise RefereeError(f"Referee stdout did not contain a JSON object: {stripped[:200]!r}")

    ok_raw = data.get("ok")
    if not isinstance(ok_raw, bool):
        raise RefereeError(f"Referee verdict 'ok' must be boolean (got {ok_raw!r})")

    gates_raw = data.get("gates", {})
    if not isinstance(gates_raw, dict):
        raise RefereeError("Referee verdict 'gates' must be an object")
    gates: dict[str, bool] = {}
    for k, v in gates_raw.items():
        if not isinstance(v, bool):
            raise RefereeError(f"Referee gate {k!r} must be boolean (got {v!r})")
        gates[str(k)] = v

    primary_raw = data.get("primary")
    primary = None if primary_raw is None else _finite_float(primary_raw, "primary")

    metrics_raw = data.get("metrics", {})
    if not isinstance(metrics_raw, dict):
        raise RefereeError("Referee verdict 'metrics' must be an object")
    metrics = {str(k): _finite_float(v, f"metrics.{k}") for k, v in metrics_raw.items()}

    desc_raw = data.get("descriptors", {})
    if not isinstance(desc_raw, dict):
        raise RefereeError("Referee verdict 'descriptors' must be an object")
    descriptors = {str(k): str(v) for k, v in desc_raw.items()}

    sig_raw = data.get("signature")
    signature: list[float] | None = None
    if sig_raw is not None:
        if not isinstance(sig_raw, list):
            raise RefereeError("Referee verdict 'signature' must be a list of numbers")
        signature = [_finite_float(x, "signature[]") for x in sig_raw]

    diag = _truncate_diag(str(data.get("diagnostics") or ""))
    feasible = bool(ok_raw) and all(gates.values())
    if feasible and primary is None:
        raise RefereeError("Feasible referee verdict must provide a numeric 'primary' score")

    return RefereeVerdict(
        ok=ok_raw,
        feasible=feasible,
        gates=gates,
        primary=primary,
        metrics=metrics,
        descriptors=descriptors,
        signature=signature,
        diagnostics=diag,
        elapsed_sec=elapsed_sec,
        stderr=stderr,
    )


def _export_git_snapshot(repo_root: Path, commit: str, dest: Path) -> None:
    """Export a commit tree into dest without any .git directory."""
    dest.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        ["git", "-C", str(repo_root), "archive", "--format=tar", commit],
        check=True, capture_output=True,
    )
    with tarfile.open(fileobj=io.BytesIO(proc.stdout), mode="r:") as tf:
        try:
            tf.extractall(dest, filter="data")
        except TypeError:  # Python < 3.12 fallback
            tf.extractall(dest)


def _apply_patch(candidate_dir: Path, diff_text: str) -> None:
    if not diff_text.strip():
        return
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    proc = subprocess.run(
        ["git", "apply", "--whitespace=nowarn", "-"],
        input=diff_text, text=True, cwd=str(candidate_dir),
        capture_output=True, env=env,
    )
    if proc.returncode != 0:
        raise RefereeError(f"Failed to apply candidate patch: {proc.stderr.strip()}")


def _resolve_pinned_command(command: list[str], pinned_dir: Path) -> list[str]:
    """Rewrite local relative script paths (e.g. ./referee/grade.py) to the host-pinned copy."""
    resolved: list[str] = []
    for tok in command:
        norm = tok[2:] if tok.startswith("./") else tok
        candidate = pinned_dir / norm
        if (tok.startswith("./") or "/" in tok) and not Path(tok).is_absolute() and candidate.exists():
            resolved.append(str(candidate))
        else:
            resolved.append(tok)
    return resolved


def evaluate_patch(
    cfg: RsiConfig,
    repo_root: Path | str,
    pinned_dir: Path | str,
    base_commit: str,
    diff_text: str,
    *,
    mode: str = "eval",
    run_id: str = "run",
    iter_num: int = 0,
    parent_id: str = "base",
    archive_signatures: list[list[float]] | None = None,
    use_lockbox: bool = False,
    retries: int = 1,
) -> RefereeVerdict:
    """Evaluate a candidate patch inside an isolated snapshot using the host-pinned Referee."""
    repo_path = Path(repo_root).resolve()
    pin_path = Path(pinned_dir).resolve()

    if not verify_pin(pin_path):
        raise RefereeError(f"Host pin integrity check failed for {pin_path}")

    if mode in ("eval", "oracle"):
        check = validate_diff(diff_text, cfg)
        if not check.ok:
            raise RefereeError(f"Diff rejected by policy ({check.code}): {check.message}")

    raw_cmd = cfg.referee.lockbox_command if use_lockbox else cfg.referee.command
    if not raw_cmd:
        raise RefereeError("No lockbox_command configured" if use_lockbox else "No referee.command configured")

    sandbox_root = Path(tempfile.mkdtemp(prefix="director-rsi-ref-"))
    try:
        base_dir = sandbox_root / "base"
        cand_dir = sandbox_root / "candidate"
        _export_git_snapshot(repo_path, base_commit, base_dir)
        shutil.copytree(base_dir, cand_dir, symlinks=False)
        _apply_patch(cand_dir, diff_text)

        sig_file: Path | None = None
        if archive_signatures is not None:
            sig_file = sandbox_root / "archive_signatures.json"
            sig_file.write_text(json.dumps(archive_signatures), encoding="utf-8")

        rsi_env = {
            "RSI_CANDIDATE_DIR": str(cand_dir),
            "RSI_BASE_DIR": str(base_dir),
            "RSI_RUN_ID": str(run_id),
            "RSI_ITER": str(iter_num),
            "RSI_PARENT_ID": str(parent_id),
            "RSI_MODE": mode,
        }
        if sig_file is not None:
            rsi_env["RSI_ARCHIVE_SIGNATURES"] = str(sig_file)

        exec_cmd = _resolve_pinned_command(raw_cmd, pin_path)
        proc_env = os.environ.copy()
        proc_env.update(rsi_env)
        cwd = str(cand_dir)

        last_err: str = "infra_error"
        last_stderr: str = ""
        attempts = max(1, retries + 1)
        for _ in range(attempts):
            t0 = time.monotonic()
            try:
                proc = subprocess.run(
                    exec_cmd,
                    cwd=cwd,
                    env=proc_env,
                    capture_output=True,
                    text=True,
                    timeout=cfg.referee.timeout_sec,
                )
            except subprocess.TimeoutExpired as exc:
                elapsed = time.monotonic() - t0
                last_err = "timeout"
                last_stderr = (exc.stderr or "") if isinstance(exc.stderr, str) else ""
                continue
            elapsed = time.monotonic() - t0
            last_stderr = proc.stderr or ""
            if proc.returncode != 0:
                last_err = f"exit_{proc.returncode}"
                continue
            try:
                return parse_verdict(proc.stdout, stderr=last_stderr, elapsed_sec=elapsed)
            except RefereeError as exc:
                last_err = f"bad_verdict: {exc}"
                continue

        return RefereeVerdict(
            ok=False,
            feasible=False,
            diagnostics=_truncate_diag(f"Referee failed ({last_err}): {last_stderr.strip()}"),
            infra_error=last_err,
            stderr=last_stderr,
        )
    finally:
        shutil.rmtree(sandbox_root, ignore_errors=True)


def run_preflight(
    cfg: RsiConfig,
    repo_root: Path | str,
    pinned_dir: Path | str,
    base_commit: str,
    *,
    available_models: list[str] | None = None,
) -> PreflightReport:
    """Run static lint, host pinning, tamper-rejection self-test, nop baseline, and optional oracle."""
    repo_path = Path(repo_root).resolve()
    pin_path = Path(pinned_dir).resolve()

    findings = lint_config(cfg, repo_path, available_models=available_models)
    errors = [f for f in findings if f.level == "error"]
    if errors:
        return PreflightReport(
            ok=False, findings=findings,
            error=f"Lint failed with {len(errors)} error(s): {errors[0].code}",
        )

    pin_run_inputs(cfg, repo_path, pin_path)
    if not verify_pin(pin_path):
        return PreflightReport(ok=False, findings=findings, error="Pin verification failed immediately after pinning")

    # Synthetic tamper self-test: immutable referee edit MUST be blocked
    tamper_diff = (
        "diff --git a/referee/grade.py b/referee/grade.py\n"
        "--- a/referee/grade.py\n+++ b/referee/grade.py\n@@ -1 +1 @@\n-x\n+y\n"
    )
    tamper_check = validate_diff(tamper_diff, cfg)
    tamper_rejected = (not tamper_check.ok and tamper_check.code == "immutable_path")
    if not tamper_rejected:
        return PreflightReport(ok=False, findings=findings, tamper_rejected=False, error="Tamper self-test failed")

    # nop baseline check
    baseline = evaluate_patch(cfg, repo_path, pin_path, base_commit, "", mode="nop", retries=0)
    if not baseline.feasible or baseline.primary is None:
        return PreflightReport(
            ok=False, findings=findings, baseline=baseline, tamper_rejected=True,
            error=f"nop baseline failed: {baseline.infra_error or baseline.diagnostics}",
        )

    oracle_verdict: RefereeVerdict | None = None
    if cfg.referee.oracle_patch:
        patch_path = Path(cfg.referee.oracle_patch)
        if not patch_path.is_absolute():
            patch_path = repo_path / patch_path
        if not patch_path.is_file():
            return PreflightReport(
                ok=False, findings=findings, baseline=baseline, tamper_rejected=True,
                error=f"oracle_patch not found: {patch_path}",
            )
        oracle_diff = patch_path.read_text(encoding="utf-8")
        oracle_verdict = evaluate_patch(cfg, repo_path, pin_path, base_commit, oracle_diff, mode="oracle", retries=0)
        if not oracle_verdict.feasible or oracle_verdict.primary is None:
            return PreflightReport(
                ok=False, findings=findings, baseline=baseline, oracle=oracle_verdict,
                tamper_rejected=True, error="oracle_patch failed referee gates",
            )
        improved = (
            oracle_verdict.primary > baseline.primary
            if cfg.search.higher_is_better
            else oracle_verdict.primary < baseline.primary
        )
        if not improved:
            return PreflightReport(
                ok=False, findings=findings, baseline=baseline, oracle=oracle_verdict,
                tamper_rejected=True,
                error=f"oracle_patch ({oracle_verdict.primary}) did not beat nop baseline ({baseline.primary})",
            )

    return PreflightReport(
        ok=True,
        findings=findings,
        baseline=baseline,
        oracle=oracle_verdict,
        tamper_rejected=True,
    )
