"""Fresh Pi-Bolt worker launcher (Herdr PTY or headless JSON) with real-time $ circuit breaker."""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import time
from typing import Any

from rsi.config import RsiConfig


@dataclass(frozen=True)
class SessionUsage:
    cost_usd: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    total_tokens: int = 0
    turns: int = 0
    session_file: Path | None = None


@dataclass(frozen=True)
class WorkerResult:
    ok: bool
    exit_code: int | None
    usage: SessionUsage
    elapsed_sec: float
    killed_reason: str | None = None  # "iter_cost_cap" | "run_cost_cap" | "iter_timeout" | "stopped"
    terminal: str | None = None
    stderr: str = ""


def read_session_cost(session_dir: Path | str, session_id: str) -> SessionUsage:
    """Parse Pi-Bolt session JSONL under session_dir and sum cost + token totals."""
    sdir = Path(session_dir)
    if not sdir.is_dir():
        return SessionUsage()

    matches = sorted(sdir.rglob(f"*{session_id}.jsonl"))
    if not matches:
        return SessionUsage()
    sfile = matches[-1]

    cost = 0.0
    inp = 0
    out = 0
    cache = 0
    total = 0
    turns = 0
    try:
        text = sfile.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return SessionUsage(session_file=sfile)

    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if obj.get("type") != "message":
            continue
        msg = obj.get("message") or {}
        usage = msg.get("usage") or {}
        if not isinstance(usage, dict):
            continue
        turns += 1
        inp += int(usage.get("input") or 0)
        out += int(usage.get("output") or 0)
        cache += int(usage.get("cacheRead") or 0)
        total += int(usage.get("totalTokens") or 0)
        cobj = usage.get("cost")
        if isinstance(cobj, dict):
            cost += float(cobj.get("total") or 0.0)
        elif isinstance(cobj, (int, float)):
            cost += float(cobj)

    return SessionUsage(
        cost_usd=cost,
        input_tokens=inp,
        output_tokens=out,
        cache_read_tokens=cache,
        total_tokens=total,
        turns=turns,
        session_file=sfile,
    )


def build_worker_prompt(
    cfg: RsiConfig,
    *,
    parent_id: str,
    parent_primary: float,
    parent_metrics: dict[str, float],
    parent_diagnostics: str,
    elites_summary: list[dict[str, Any]],
    dead_ends: list[dict[str, Any]],
    strategy_notes: str = "",
    probe_names: list[str] | None = None,
    directive: str = "",
) -> str:
    """Build a compact, structured optimization brief (never includes lockbox info)."""
    direction = "higher is better" if cfg.search.higher_is_better else "lower is better"
    lines = [
        f"# RSI Optimization Task — {cfg.project.name}",
        "",
        "## Goal",
        cfg.project.goal or "Improve the primary metric while passing all referee gates.",
        f"Direction: **{direction}**.",
        "",
        "## Strict Editing Rules",
        f"- You MAY ONLY edit files matching: {', '.join(cfg.project.mutable_paths)}",
        f"- NEVER touch immutable paths ({', '.join(cfg.project.immutable_paths)}), NEVER add symlinks, and keep total diff <= {cfg.project.max_diff_lines} lines across <= {cfg.project.max_files_changed} files.",
        "- Do NOT commit or run git push; leave clean edits in the working tree and stop when ready.",
        "- Do NOT call ask_user_question; you are running unattended.",
        "- Before editing, list the ways your change could fail the gates or improve the metric without real improvement.",
        "",
        f"## Current Parent ({parent_id})",
        f"- Primary score: {parent_primary}",
        f"- Metrics: {json.dumps(parent_metrics, sort_keys=True)}",
    ]
    if parent_diagnostics:
        lines.append(f"- Diagnostics: {parent_diagnostics}")
    if directive:
        lines.extend(["", "## Exploration Directive", directive])
    if elites_summary:
        lines.extend(["", "## Current Archive Frontier (Top Elites)"])
        for row in elites_summary[:5]:
            lines.append(f"- {row['entry_id']}: primary={row['primary']} descriptors={row.get('descriptors', {})}")
    if dead_ends:
        lines.extend(["", "## Dead Ends From This Parent (Do NOT Repeat)"])
        for d in dead_ends[:5]:
            lines.append(f"- iter {d['iter']} ({d['reason']}): {d.get('summary') or d.get('diff_hash')}")
    if strategy_notes.strip():
        bounded = "\n".join(strategy_notes.splitlines()[: cfg.outer_loop.max_strategy_lines])
        lines.extend(["", "## Strategy Notes", bounded])
    if probe_names:
        lines.extend([
            "",
            "## Available Helper Probes (on $PATH)",
            ", ".join(sorted(probe_names)),
        ])
    return "\n".join(lines) + "\n"


def build_pi_argv(
    cfg: RsiConfig,
    *,
    session_dir: Path,
    session_id: str,
    model: str | None,
    effort: str | None,
    prompt_file: Path,
    extensions: list[Path] | None = None,
    mode: str | None = None,
    task_msg: str = "Execute the optimization task in your appended instructions, leave clean edits in the working tree, and stop.",
) -> list[str]:
    """Assemble the exact pi-bolt CLI invocation for a fresh isolated worker."""
    raw_cmd = os.environ.get("RSI_PI_BOLT") or cfg.worker.pi_command or "pi-bolt"
    argv = shlex.split(raw_cmd)
    run_mode = mode or cfg.worker.mode

    if run_mode == "herdr":
        argv.append("--herdr-pi")
    else:
        argv.extend(["--mode", "json", "-p"])

    argv.extend([
        "--session-dir", str(session_dir),
        "--session-id", session_id,
        "--append-system-prompt", str(prompt_file),
    ])
    if model:
        argv.extend(["--model", model])
    if effort:
        argv.extend(["--thinking", effort])
    for tool in cfg.worker.exclude_tools:
        argv.extend(["--exclude-tools", tool])
    for ext in (extensions or []):
        argv.extend(["-e", str(ext)])
    if cfg.worker.offline:
        argv.append("--offline")
    if cfg.worker.extra_args:
        argv.extend(cfg.worker.extra_args)
    if run_mode != "herdr":
        argv.append(task_msg)
    return argv


def _terminate_proc(proc: subprocess.Popen[str]) -> None:
    try:
        proc.terminate()
        try:
            proc.wait(timeout=3)
            return
        except subprocess.TimeoutExpired:
            pass
        proc.kill()
        proc.wait(timeout=3)
    except OSError:
        pass


def _hc_json(args: list[str]) -> dict[str, Any] | None:
    proc = subprocess.run(["hc", *args, "--json"], capture_output=True, text=True)
    if proc.returncode != 0:
        return None
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError:
        return None


def _fnv1a_8_str(s: str) -> str:
    h = 0x811C9DC5
    for b in s.encode("utf-8"):
        h ^= b
        h = (h * 0x01000193) & 0xFFFFFFFF
    return f"{h:08x}"


def _parse_must_frontmatter(path: Path) -> tuple[bool, str] | None:
    """Return (is_must_rule, slot_key) for a non-session pi-sawtooth Markdown file, or None."""
    try:
        if path.is_symlink() or not path.is_file():
            return None
        with path.open("rb") as fh:
            head = fh.read(4096).decode("utf-8", errors="ignore")
    except OSError:
        return None
    lines = head.splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    meta: dict[str, str] = {}
    for line in lines[1:]:
        if line.strip() == "---":
            break
        k, sep, raw = line.partition(":")
        if sep:
            v = raw.strip().strip("\'\"")
            meta[k.strip().lower()] = v
    mtype = meta.get("type", "").strip().lower()
    if mtype == "session":
        return None
    title = meta.get("title", "").strip()
    tags = meta.get("tags", "").lower()
    kind = meta.get("kind", "").strip().lower()
    is_must = (
        kind == "must"
        or title.upper().startswith("MUST")
        or bool(re.search(r"\bmust\b", tags))
    )
    if not is_must:
        return (False, "")
    scope = meta.get("scope", "").strip().lower()
    slot = meta.get("slot", "").strip().lower()
    norm_title = re.sub(r"\s+", " ", title.lower())
    slot_key = f"{mtype}|{scope}|slot:{slot}" if slot else (f"{mtype}|{scope}|title:{norm_title}" if norm_title else "")
    return (True, slot_key)


def seed_trial_sawtooth_must_rules(repo_root: Path, dst_mem_dir: Path, base_env: dict[str, str]) -> int:
    """Seed verified non-session MUST rules from base project memory into an isolated trial store."""
    if base_env.get("PI_SAWTOOTH_MEMORY_DISABLE") == "1":
        return 0
    mem_override = base_env.get("PI_SAWTOOTH_MEMORY_DIR", "").strip()
    agent_dir = Path(base_env.get("PI_CODING_AGENT_DIR") or (Path.home() / ".pi" / "agent")).expanduser()
    src_mem_home = Path(mem_override).expanduser() if mem_override else (agent_dir / "memory")
    src_mem_root = src_mem_home / "memories"
    if not src_mem_root.is_dir() or src_mem_root.is_symlink() or src_mem_home.resolve() == dst_mem_dir.resolve():
        return 0

    slug_dir: Path | None = None
    if (repo_root / ".git").exists():
        proc = subprocess.run(
            ["git", "-C", str(repo_root), "rev-list", "--max-parents=0", "HEAD"],
            capture_output=True, text=True, check=False,
        )
        if proc.returncode == 0:
            try:
                dirs = sorted(d.name for d in src_mem_root.iterdir() if d.is_dir() and not d.is_symlink() and d.name != "_global")
            except OSError:
                dirs = []
            for oid in proc.stdout.splitlines():
                sha8 = oid.strip()[:8]
                if len(sha8) == 8:
                    match = next((d for d in dirs if d.endswith("-" + sha8)), None)
                    if match:
                        slug_dir = src_mem_root / match
                        break
    if slug_dir is None:
        slug_base = re.sub(r"[^a-z0-9._-]+", "-", repo_root.name.lower()).strip("-") or "workspace"
        cand = src_mem_root / f"{slug_base}-{_fnv1a_8_str(str(repo_root.resolve()))}"
        if cand.is_dir() and not cand.is_symlink():
            slug_dir = cand

    copied = 0
    for src_dir in (slug_dir, src_mem_root / "_global"):
        if src_dir is None or not src_dir.is_dir() or src_dir.is_symlink():
            continue
        try:
            files = sorted(
                (f for f in src_dir.iterdir() if f.suffix == ".md" and not f.is_symlink() and f.is_file()),
                key=lambda p: p.name,
                reverse=True,
            )
        except OSError:
            continue
        seen_slots: set[str] = set()
        dst_sub = dst_mem_dir / "memories" / src_dir.name
        for f in files:
            parsed = _parse_must_frontmatter(f)
            if not parsed or not parsed[0]:
                continue
            slot_key = parsed[1]
            if slot_key:
                if slot_key in seen_slots:
                    continue
                seen_slots.add(slot_key)
            dst_sub.mkdir(parents=True, exist_ok=True)
            (dst_sub / f.name).write_bytes(f.read_bytes())
            copied += 1
    return copied


def run_worker(
    cfg: RsiConfig,
    *,
    repo_root: Path,
    worktree: Path,
    session_dir: Path,
    session_id: str,
    model: str | None,
    effort: str | None,
    prompt_file: Path,
    run_id: str,
    iter_num: int,
    harness_version: str = "v000",
    probes_dir: Path | None = None,
    extensions: list[Path] | None = None,
    max_iter_cost_usd: float,
    remaining_budget_usd: float,
    max_iter_minutes: float,
    stop_file: Path | None = None,
    sawtooth_dir: Path | None = None,
    poll_interval: float = 0.5,
    task_msg: str = "Execute the optimization task in your appended instructions, leave clean edits in the working tree, and stop.",
) -> WorkerResult:
    """Run one fresh Pi-Bolt worker with per-trial memory isolation and live cost/timeout breakers."""
    session_dir.mkdir(parents=True, exist_ok=True)
    safe_sid = re.sub(r"[^A-Za-z0-9._-]+", "_", session_id).strip("_") or "trial"
    sawtooth_root = sawtooth_dir if sawtooth_dir is not None else (session_dir.parent / "sawtooth" / safe_sid)
    sawtooth_mem = sawtooth_root / "memory"
    sawtooth_rec = sawtooth_root / "records"
    sawtooth_mem.mkdir(parents=True, exist_ok=True)
    sawtooth_rec.mkdir(parents=True, exist_ok=True)

    env = os.environ.copy()
    seed_trial_sawtooth_must_rules(repo_root, sawtooth_mem, env)
    env.pop("HC_TERMINAL_ID", None)
    env.pop("HC_SCOPE", None)
    worker_env_sets = [
        f"PI_SAWTOOTH_MEMORY_DIR={sawtooth_mem}",
        f"PI_SAWTOOTH_PROJECT_DIR={sawtooth_rec}",
        "PI_SAWTOOTH_DISABLE_BG_SYNC=1",
    ]
    for kv in worker_env_sets:
        k, v = kv.split("=", 1)
        env[k] = v
    if probes_dir is not None and probes_dir.is_dir():
        env["PATH"] = f"{probes_dir}:{env.get('PATH', '')}"
        worker_env_sets.append(f"PATH={env['PATH']}")

    t0 = time.monotonic()
    deadline = t0 + max_iter_minutes * 60.0

    def check_breakers() -> tuple[SessionUsage, str | None]:
        usage = read_session_cost(session_dir, session_id)
        if stop_file is not None and stop_file.exists():
            return usage, "stopped"
        if usage.cost_usd > remaining_budget_usd:
            return usage, "run_cost_cap"
        if usage.cost_usd > max_iter_cost_usd:
            return usage, "iter_cost_cap"
        if time.monotonic() >= deadline:
            return usage, "iter_timeout"
        return usage, None

    if cfg.worker.mode == "herdr":
        pi_argv = build_pi_argv(
            cfg,
            session_dir=session_dir,
            session_id=session_id,
            model=model,
            effort=effort,
            prompt_file=prompt_file,
            extensions=extensions,
            mode="herdr",
        )
        short_run = run_id[-8:]
        name = f"rsi-{short_run}-i{iter_num}"
        hc_cmd = [
            "hc", "run", "--bg", "--no-parent", "--no-notify", "--json",
            "--cwd", str(worktree),
            "--name", name,
            "--label", "orbit.role=rsi",
            "--label", f"orbit.root={repo_root}",
            "--label", f"orbit.slug=rsi-{iter_num}",
            "--label", f"orbit.rsi.run={run_id}",
            "--label", f"orbit.rsi.iter={iter_num}",
            "--label", f"orbit.rsi.harness={harness_version}",
            "--", "env", *worker_env_sets, *pi_argv,
        ]
        spawn = subprocess.run(hc_cmd, capture_output=True, text=True, env=env)
        if spawn.returncode != 0:
            return WorkerResult(False, spawn.returncode, SessionUsage(), time.monotonic() - t0, stderr=spawn.stderr)
        try:
            addr = json.loads(spawn.stdout).get("address") or name
        except json.JSONDecodeError:
            addr = name

        subprocess.run(["hc", "wait", addr, "--timeout", "20"], capture_output=True, text=True, env=env)
        subprocess.run(["hc", "send", addr, task_msg], capture_output=True, text=True, env=env)

        killed: str | None = None
        exit_code: int | None = 0
        while True:
            usage, reason = check_breakers()
            if reason is not None:
                killed = reason
                subprocess.run(["hc", "kill", addr], capture_output=True, text=True, env=env)
                break
            info = _hc_json(["get", addr])
            if not info or info.get("state") != "live":
                exit_code = info.get("exit_code") if info else None
                break
            status = (info.get("status") or {}).get("state")
            if status == "idle" and usage.turns > 0:
                subprocess.run(["hc", "kill", addr], capture_output=True, text=True, env=env)
                break
            time.sleep(poll_interval)

        final_usage = read_session_cost(session_dir, session_id)
        return WorkerResult(
            ok=(killed is None and (exit_code in (0, None))),
            exit_code=exit_code,
            usage=final_usage,
            elapsed_sec=time.monotonic() - t0,
            killed_reason=killed,
            terminal=addr,
        )

    pi_argv = build_pi_argv(
        cfg,
        session_dir=session_dir,
        session_id=session_id,
        model=model,
        effort=effort,
        prompt_file=prompt_file,
        extensions=extensions,
        mode="headless",
        task_msg=task_msg,
    )
    proc = subprocess.Popen(
        pi_argv,
        cwd=str(worktree),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    killed = None
    while proc.poll() is None:
        _, reason = check_breakers()
        if reason is not None:
            killed = reason
            _terminate_proc(proc)
            break
        time.sleep(poll_interval)

    try:
        _, stderr = proc.communicate(timeout=3)
    except subprocess.TimeoutExpired:
        _terminate_proc(proc)
        stderr = ""

    final_usage = read_session_cost(session_dir, session_id)
    if killed is None:
        if final_usage.cost_usd > remaining_budget_usd:
            killed = "run_cost_cap"
        elif final_usage.cost_usd > max_iter_cost_usd:
            killed = "iter_cost_cap"

    return WorkerResult(
        ok=(killed is None and proc.returncode == 0),
        exit_code=proc.returncode,
        usage=final_usage,
        elapsed_sec=time.monotonic() - t0,
        killed_reason=killed,
        stderr=(stderr or "")[-2000:],
    )
