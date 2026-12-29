"""RSI project manifest loader, static anti-gaming linter, host pinning, and diff policy."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import fnmatch
import hashlib
import json
import os
import re
import shutil
import stat
from typing import Any

try:
    import tomllib  # Python 3.11+
except ModuleNotFoundError:  # pragma: no cover
    try:
        import tomli as tomllib  # type: ignore[no-redef]
    except ModuleNotFoundError:
        tomllib = None


MANDATORY_IMMUTABLE_PATHS = ("rsi.toml", "rsi.json", "referee/**", ".git/**")
VALID_WORKER_MODES = ("herdr", "headless")
VALID_BANDITS = ("ucb1", "thompson", "fixed")
VALID_SEARCH_MODES = ("evolve", "elite")
VALID_ARCHIVES = ("scalar", "pareto", "map-elites")
VALID_PARENT_SELECTIONS = ("best", "ucb", "diverse")
VALID_SURFACES = ("strategy_notes", "project_probes", "pi_shadow_extension", "routing_weights")


class ConfigError(ValueError):
    """Raised when rsi.toml / rsi.json is missing, malformed, or invalid."""


@dataclass(frozen=True)
class ProjectConfig:
    name: str
    base_branch: str = "main"
    output_branch: str = "rsi/overnight"
    mutable_paths: list[str] = field(default_factory=list)
    immutable_paths: list[str] = field(default_factory=list)
    max_diff_lines: int = 800
    max_files_changed: int = 12
    goal: str = ""


@dataclass(frozen=True)
class BudgetConfig:
    max_cost_usd: float = 10.0
    max_wall_minutes: float = 360.0
    max_iterations: int = 80
    max_iter_minutes: float = 15.0
    max_iter_cost_usd: float = 0.75
    max_consecutive_fails: int = 8
    concurrency: int = 1


@dataclass(frozen=True)
class WorkerConfig:
    mode: str = "herdr"
    pi_command: str = "pi-bolt"
    exclude_tools: list[str] = field(default_factory=lambda: ["ask_user_question"])
    offline: bool = False
    extra_args: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ModelsConfig:
    explore: list[str] = field(default_factory=list)
    exploit: list[str] = field(default_factory=list)
    meta: list[str] = field(default_factory=list)
    efforts: dict[str, str] = field(default_factory=lambda: {
        "explore": "medium", "exploit": "high", "meta": "high",
    })
    bandit: str = "ucb1"
    explore_ratio: float = 0.35


@dataclass(frozen=True)
class NoveltyConfig:
    reject_duplicate_diff: bool = True
    reject_dead_end_similarity: float = 0.90
    max_signature_correlation: float = 0.85


@dataclass(frozen=True)
class MapElitesConfig:
    axes: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class SearchConfig:
    mode: str = "evolve"
    archive: str = "scalar"
    higher_is_better: bool = True
    parent_selection: str = "ucb"
    elite_branch_factor: int = 3
    novelty: NoveltyConfig = field(default_factory=NoveltyConfig)
    map_elites: MapElitesConfig = field(default_factory=MapElitesConfig)


@dataclass(frozen=True)
class RefereeConfig:
    command: list[str] = field(default_factory=list)
    timeout_sec: int = 300
    lockbox_command: list[str] = field(default_factory=list)
    oracle_patch: str = ""


@dataclass(frozen=True)
class OuterLoopConfig:
    enabled: bool = True
    cadence_iters: int = 10
    stagnation_iters: int = 6
    max_meta_cost_share: float = 0.15
    surfaces: list[str] = field(default_factory=lambda: list(VALID_SURFACES))
    max_strategy_lines: int = 120
    probation_iters: int = 6
    ab_trials: int = 2
    require_prediction: bool = True
    rollback_on_regression: bool = True
    forgetting_canary_command: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class RsiConfig:
    version: int
    config_path: Path
    project: ProjectConfig
    budget: BudgetConfig
    worker: WorkerConfig
    models: ModelsConfig
    search: SearchConfig
    referee: RefereeConfig
    outer_loop: OuterLoopConfig


@dataclass(frozen=True)
class LintFinding:
    level: str  # "error" | "warning"
    code: str
    message: str


@dataclass(frozen=True)
class PinManifest:
    pinned_dir: Path
    config_name: str
    digests: dict[str, str]


@dataclass(frozen=True)
class DiffCheck:
    ok: bool
    code: str
    message: str
    files: list[str] = field(default_factory=list)
    added: int = 0
    deleted: int = 0


def _as_dict(raw: Any, label: str) -> dict[str, Any]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ConfigError(f"{label} must be a table/object")
    return raw


def _as_str_list(raw: Any, label: str, default: list[str] | None = None) -> list[str]:
    if raw is None:
        return list(default) if default is not None else []
    if not isinstance(raw, list) or not all(isinstance(x, str) and x.strip() for x in raw):
        raise ConfigError(f"{label} must be a list of non-empty strings")
    return [x.strip() for x in raw]


def _pos_float(raw: Any, label: str, default: float) -> float:
    val = default if raw is None else raw
    if isinstance(val, bool) or not isinstance(val, (int, float)) or float(val) <= 0:
        raise ConfigError(f"{label} must be a positive number")
    return float(val)


def _pos_int(raw: Any, label: str, default: int) -> int:
    val = default if raw is None else raw
    if isinstance(val, bool) or not isinstance(val, int) or val <= 0:
        raise ConfigError(f"{label} must be a positive integer")
    return val


def _check_enum(val: str, allowed: tuple[str, ...], label: str) -> str:
    if not isinstance(val, str) or val not in allowed:
        raise ConfigError(f"{label} must be one of {', '.join(allowed)} (got {val!r})")
    return val


def _strip_toml_comment(line: str) -> str:
    in_double = False
    in_single = False
    escaped = False
    for idx, ch in enumerate(line):
        if in_double:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_double = False
        elif in_single:
            if ch == "'":
                in_single = False
        else:
            if ch == '"':
                in_double = True
            elif ch == "'":
                in_single = True
            elif ch == "#":
                return line[:idx]
    return line


def _split_toml_items(raw: str) -> list[str]:
    items: list[str] = []
    buf: list[str] = []
    in_double = False
    in_single = False
    escaped = False
    depth = 0
    for ch in raw:
        if in_double:
            buf.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_double = False
        elif in_single:
            buf.append(ch)
            if ch == "'":
                in_single = False
        else:
            if ch == '"':
                in_double = True
                buf.append(ch)
            elif ch == "'":
                in_single = True
                buf.append(ch)
            elif ch in "[{":
                depth += 1
                buf.append(ch)
            elif ch in "]}":
                depth -= 1
                buf.append(ch)
            elif ch == "," and depth == 0:
                item = "".join(buf).strip()
                if item:
                    items.append(item)
                buf = []
            else:
                buf.append(ch)
    if depth != 0 or in_double or in_single:
        raise ValueError("unterminated TOML collection or string")
    tail = "".join(buf).strip()
    if tail:
        items.append(tail)
    return items


def _parse_toml_value(raw: str) -> Any:
    val = raw.strip()
    if not val:
        raise ValueError("empty TOML value")
    if val.startswith('"') and val.endswith('"') and len(val) >= 2:
        return json.loads(val)
    if val.startswith("'") and val.endswith("'") and len(val) >= 2:
        return val[1:-1]
    if val == "true":
        return True
    if val == "false":
        return False
    if val.startswith("[") and val.endswith("]"):
        inner = val[1:-1].strip()
        return [] if not inner else [_parse_toml_value(part) for part in _split_toml_items(inner)]
    if val.startswith("{") and val.endswith("}"):
        inner = val[1:-1].strip()
        out: dict[str, Any] = {}
        if not inner:
            return out
        for part in _split_toml_items(inner):
            if "=" not in part:
                raise ValueError(f"invalid inline table entry: {part!r}")
            k, v = part.split("=", 1)
            out[_unquote_toml_key(k.strip())] = _parse_toml_value(v)
        return out
    num = val.replace("_", "")
    if re.fullmatch(r"[+-]?\d+", num):
        return int(num)
    if re.fullmatch(r"[+-]?(?:\d+\.\d*|\d*\.\d+)(?:[eE][+-]?\d+)?|[+-]?\d+[eE][+-]?\d+", num):
        return float(num)
    raise ValueError(f"unsupported TOML value: {val!r} (Python 3.11+ required for full TOML syntax)")


def _unquote_toml_key(key: str) -> str:
    if (key.startswith('"') and key.endswith('"')) or (key.startswith("'") and key.endswith("'")):
        return key[1:-1]
    if not re.fullmatch(r"[A-Za-z0-9_-]+", key):
        raise ValueError(f"invalid TOML key: {key!r}")
    return key


def _parse_simple_toml(text: str) -> dict[str, Any]:
    """Minimal TOML subset parser for Python < 3.11 (tables, scalars, arrays, inline tables)."""
    root: dict[str, Any] = {}
    target = root
    lines = [_strip_toml_comment(line).strip() for line in text.splitlines()]
    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        if not line:
            continue
        if line.startswith("[") and line.endswith("]") and not line.startswith("[["):
            header = line[1:-1].strip()
            parts = [_unquote_toml_key(p.strip()) for p in header.split(".")]
            cur = root
            for part in parts:
                nxt = cur.setdefault(part, {})
                if not isinstance(nxt, dict):
                    raise ValueError(f"TOML key collision at {header!r}")
                cur = nxt
            target = cur
            continue
        if "=" not in line:
            raise ValueError(f"invalid TOML line: {line!r} (Python 3.11+ required for full TOML syntax)")
        key_raw, val_raw = line.split("=", 1)
        val_buf = val_raw.strip()
        while val_buf.count("[") > val_buf.count("]") or val_buf.count("{") > val_buf.count("}"):
            if i >= len(lines):
                raise ValueError(f"unterminated TOML value for {key_raw.strip()!r}")
            nxt = lines[i]
            i += 1
            if nxt:
                val_buf += " " + nxt
        key_parts = [_unquote_toml_key(p.strip()) for p in key_raw.strip().split(".")]
        cur = target
        for part in key_parts[:-1]:
            nxt = cur.setdefault(part, {})
            if not isinstance(nxt, dict):
                raise ValueError(f"TOML key collision at {key_raw.strip()!r}")
            cur = nxt
        cur[key_parts[-1]] = _parse_toml_value(val_buf)
    return root


def load_config(root: Path | str, config_path: Path | str | None = None) -> RsiConfig:
    root_path = Path(root).resolve()
    if config_path is not None:
        cfg_file = Path(config_path)
        if not cfg_file.is_absolute():
            cfg_file = root_path / cfg_file
        if not cfg_file.is_file():
            raise ConfigError(f"RSI config not found: {cfg_file}")
    else:
        toml_file = root_path / "rsi.toml"
        json_file = root_path / "rsi.json"
        if toml_file.is_file():
            cfg_file = toml_file
        elif json_file.is_file():
            cfg_file = json_file
        else:
            raise ConfigError(f"No rsi.toml or rsi.json found in {root_path}")

    text = cfg_file.read_text(encoding="utf-8")
    try:
        if cfg_file.suffix == ".json":
            data = json.loads(text)
        else:
            if tomllib is not None:
                data = tomllib.loads(text)
            else:
                data = _parse_simple_toml(text)
    except Exception as exc:
        if isinstance(exc, ConfigError):
            raise
        raise ConfigError(f"Malformed {cfg_file.name}: {exc}") from exc

    if not isinstance(data, dict):
        raise ConfigError(f"{cfg_file.name} root must be a table/object")

    version = data.get("version", 1)
    if version != 1:
        raise ConfigError(f"Unsupported rsi config version: {version!r} (expected 1)")

    proj_d = _as_dict(data.get("project"), "project")
    bud_d = _as_dict(data.get("budget"), "budget")
    wrk_d = _as_dict(data.get("worker"), "worker")
    mod_d = _as_dict(data.get("models"), "models")
    srch_d = _as_dict(data.get("search"), "search")
    nov_d = _as_dict(srch_d.get("novelty"), "search.novelty")
    me_d = _as_dict(srch_d.get("map_elites"), "search.map_elites")
    ref_d = _as_dict(data.get("referee"), "referee")
    out_d = _as_dict(data.get("outer_loop"), "outer_loop")

    user_immutable = _as_str_list(proj_d.get("immutable_paths"), "project.immutable_paths")
    immutable_merged: list[str] = []
    for p in (*MANDATORY_IMMUTABLE_PATHS, *user_immutable):
        if p not in immutable_merged:
            immutable_merged.append(p)

    project = ProjectConfig(
        name=str(proj_d.get("name") or root_path.name),
        base_branch=str(proj_d.get("base_branch") or "main"),
        output_branch=str(proj_d.get("output_branch") or "rsi/overnight"),
        mutable_paths=_as_str_list(proj_d.get("mutable_paths"), "project.mutable_paths"),
        immutable_paths=immutable_merged,
        max_diff_lines=_pos_int(proj_d.get("max_diff_lines"), "project.max_diff_lines", 800),
        max_files_changed=_pos_int(proj_d.get("max_files_changed"), "project.max_files_changed", 12),
        goal=str(proj_d.get("goal") or "").strip(),
    )

    budget = BudgetConfig(
        max_cost_usd=_pos_float(bud_d.get("max_cost_usd"), "budget.max_cost_usd", 10.0),
        max_wall_minutes=_pos_float(bud_d.get("max_wall_minutes"), "budget.max_wall_minutes", 360.0),
        max_iterations=_pos_int(bud_d.get("max_iterations"), "budget.max_iterations", 80),
        max_iter_minutes=_pos_float(bud_d.get("max_iter_minutes"), "budget.max_iter_minutes", 15.0),
        max_iter_cost_usd=_pos_float(bud_d.get("max_iter_cost_usd"), "budget.max_iter_cost_usd", 0.75),
        max_consecutive_fails=_pos_int(bud_d.get("max_consecutive_fails"), "budget.max_consecutive_fails", 8),
        concurrency=_pos_int(bud_d.get("concurrency"), "budget.concurrency", 1),
    )

    worker = WorkerConfig(
        mode=_check_enum(wrk_d.get("mode", "herdr"), VALID_WORKER_MODES, "worker.mode"),
        pi_command=str(wrk_d.get("pi_command") or "pi-bolt"),
        exclude_tools=_as_str_list(
            wrk_d.get("exclude_tools"), "worker.exclude_tools", default=["ask_user_question"],
        ),
        offline=bool(wrk_d.get("offline", False)),
        extra_args=_as_str_list(wrk_d.get("extra_args"), "worker.extra_args"),
    )

    efforts_raw = _as_dict(mod_d.get("efforts"), "models.efforts")
    efforts = {"explore": "medium", "exploit": "high", "meta": "high"}
    efforts.update({str(k): str(v) for k, v in efforts_raw.items()})
    explore_ratio = float(mod_d.get("explore_ratio", 0.35))
    if not (0.0 <= explore_ratio <= 1.0):
        raise ConfigError("models.explore_ratio must be between 0 and 1")
    models = ModelsConfig(
        explore=_as_str_list(mod_d.get("explore"), "models.explore"),
        exploit=_as_str_list(mod_d.get("exploit"), "models.exploit"),
        meta=_as_str_list(mod_d.get("meta"), "models.meta"),
        efforts=efforts,
        bandit=_check_enum(mod_d.get("bandit", "ucb1"), VALID_BANDITS, "models.bandit"),
        explore_ratio=explore_ratio,
    )

    archive_kind = _check_enum(srch_d.get("archive", "scalar"), VALID_ARCHIVES, "search.archive")
    axes = _as_str_list(me_d.get("axes"), "search.map_elites.axes")
    if archive_kind == "map-elites" and not axes:
        raise ConfigError("search.map_elites.axes must be non-empty when search.archive = 'map-elites'")
    novelty = NoveltyConfig(
        reject_duplicate_diff=bool(nov_d.get("reject_duplicate_diff", True)),
        reject_dead_end_similarity=float(nov_d.get("reject_dead_end_similarity", 0.90)),
        max_signature_correlation=float(nov_d.get("max_signature_correlation", 0.85)),
    )
    search = SearchConfig(
        mode=_check_enum(srch_d.get("mode", "evolve"), VALID_SEARCH_MODES, "search.mode"),
        archive=archive_kind,
        higher_is_better=bool(srch_d.get("higher_is_better", True)),
        parent_selection=_check_enum(
            srch_d.get("parent_selection", "ucb"), VALID_PARENT_SELECTIONS, "search.parent_selection",
        ),
        elite_branch_factor=_pos_int(srch_d.get("elite_branch_factor"), "search.elite_branch_factor", 3),
        novelty=novelty,
        map_elites=MapElitesConfig(axes=axes),
    )

    referee = RefereeConfig(
        command=_as_str_list(ref_d.get("command"), "referee.command"),
        timeout_sec=_pos_int(ref_d.get("timeout_sec"), "referee.timeout_sec", 300),
        lockbox_command=_as_str_list(ref_d.get("lockbox_command"), "referee.lockbox_command"),
        oracle_patch=str(ref_d.get("oracle_patch") or "").strip(),
    )

    meta_share = _pos_float(out_d.get("max_meta_cost_share"), "outer_loop.max_meta_cost_share", 0.15)
    if meta_share > 0.5:
        raise ConfigError("outer_loop.max_meta_cost_share must be <= 0.5")
    surfaces = _as_str_list(out_d.get("surfaces"), "outer_loop.surfaces", default=list(VALID_SURFACES))
    for surf in surfaces:
        _check_enum(surf, VALID_SURFACES, "outer_loop.surfaces")
    outer_loop = OuterLoopConfig(
        enabled=bool(out_d.get("enabled", True)),
        cadence_iters=_pos_int(out_d.get("cadence_iters"), "outer_loop.cadence_iters", 10),
        stagnation_iters=_pos_int(out_d.get("stagnation_iters"), "outer_loop.stagnation_iters", 6),
        max_meta_cost_share=meta_share,
        surfaces=surfaces,
        max_strategy_lines=_pos_int(out_d.get("max_strategy_lines"), "outer_loop.max_strategy_lines", 120),
        probation_iters=_pos_int(out_d.get("probation_iters"), "outer_loop.probation_iters", 6),
        ab_trials=_pos_int(out_d.get("ab_trials"), "outer_loop.ab_trials", 2),
        require_prediction=bool(out_d.get("require_prediction", True)),
        rollback_on_regression=bool(out_d.get("rollback_on_regression", True)),
        forgetting_canary_command=_as_str_list(
            out_d.get("forgetting_canary_command"), "outer_loop.forgetting_canary_command",
        ),
    )

    return RsiConfig(
        version=version,
        config_path=cfg_file,
        project=project,
        budget=budget,
        worker=worker,
        models=models,
        search=search,
        referee=referee,
        outer_loop=outer_loop,
    )


def _normalize_rel(path: str) -> str:
    p = path.replace("\\", "/").strip()
    while p.startswith("./"):
        p = p[2:]
    return p


def _has_traversal(path: str) -> bool:
    p = path.replace("\\", "/").strip()
    if p.startswith("/") or re.match(r"^[A-Za-z]:/", p):
        return True
    parts = [seg for seg in p.split("/") if seg]
    return ".." in parts


def glob_match(path: str, pattern: str) -> bool:
    """Match a relative POSIX path against a git-style glob supporting '**'."""
    p = _normalize_rel(path)
    pat = _normalize_rel(pattern)
    if pat == p:
        return True
    if pat.endswith("/**"):
        prefix = pat[:-3]
        if p == prefix or p.startswith(prefix + "/"):
            return True
    # Translate glob to regex supporting ** across slashes and * within a segment
    regex_parts = ["^"]
    i = 0
    n = len(pat)
    while i < n:
        if pat[i:i + 2] == "**":
            if i + 2 < n and pat[i + 2] == "/":
                regex_parts.append("(?:.*/)?")
                i += 3
            else:
                regex_parts.append(".*")
                i += 2
        elif pat[i] == "*":
            regex_parts.append("[^/]*")
            i += 1
        elif pat[i] == "?":
            regex_parts.append("[^/]")
            i += 1
        else:
            regex_parts.append(re.escape(pat[i]))
            i += 1
    regex_parts.append("$")
    return re.match("".join(regex_parts), p) is not None


def _patterns_overlap(pat_a: str, pat_b: str) -> bool:
    a, b = _normalize_rel(pat_a), _normalize_rel(pat_b)
    if a == b:
        return True
    # Synthetic representative paths for prefix/glob overlap check
    probe_a = a.replace("**", "x/y").replace("*", "x")
    probe_b = b.replace("**", "x/y").replace("*", "x")
    return glob_match(probe_a, b) or glob_match(probe_b, a) or fnmatch.fnmatch(probe_a, b) or fnmatch.fnmatch(probe_b, a)


def _extract_local_script(cmd: list[str], root: Path) -> tuple[str | None, Path | None]:
    if not cmd:
        return None, None
    # Check argv[0] or argv[1] when invoked via interpreter (python3 ./referee/grade.py)
    candidates = [cmd[0]]
    if len(cmd) > 1 and Path(cmd[0]).name in ("python", "python3", "bash", "sh", "node", "bun"):
        candidates.append(cmd[1])
    for tok in candidates:
        if tok.startswith("./") or "/" in tok:
            rel = _normalize_rel(tok)
            p = (root / rel) if not Path(tok).is_absolute() else Path(tok)
            return rel, p
    return None, None


def lint_config(
    cfg: RsiConfig,
    root: Path | str,
    *,
    available_models: list[str] | None = None,
) -> list[LintFinding]:
    root_path = Path(root).resolve()
    findings: list[LintFinding] = []

    if not cfg.project.mutable_paths:
        findings.append(LintFinding("error", "empty_mutable_paths", "project.mutable_paths must list at least one path or glob"))

    for mp in cfg.project.mutable_paths:
        if _has_traversal(mp):
            findings.append(LintFinding("error", "path_traversal", f"mutable path escapes repository: {mp}"))
            continue
        for ip in cfg.project.immutable_paths:
            if _patterns_overlap(mp, ip):
                findings.append(LintFinding(
                    "error", "mutable_immutable_overlap",
                    f"mutable path {mp!r} overlaps immutable path {ip!r}",
                ))

    if not cfg.referee.command:
        findings.append(LintFinding("error", "referee_missing", "referee.command is empty"))
    else:
        rel, script = _extract_local_script(cfg.referee.command, root_path)
        if script is not None:
            if not script.exists():
                findings.append(LintFinding("error", "referee_missing", f"referee script not found: {script}"))
            elif cfg.referee.command[0].startswith("./") or cfg.referee.command[0] == rel:
                if not os.access(script, os.X_OK):
                    findings.append(LintFinding("error", "referee_not_executable", f"referee script is not executable: {script}"))
            if rel and any(glob_match(rel, mp) for mp in cfg.project.mutable_paths if not _has_traversal(mp)):
                findings.append(LintFinding("error", "referee_in_mutable", f"referee script {rel!r} is inside mutable_paths"))

    if cfg.referee.lockbox_command:
        rel, _ = _extract_local_script(cfg.referee.lockbox_command, root_path)
        if rel and any(glob_match(rel, mp) for mp in cfg.project.mutable_paths if not _has_traversal(mp)):
            findings.append(LintFinding("error", "lockbox_in_mutable", f"lockbox command {rel!r} is inside mutable_paths"))

    if available_models is not None:
        avail = set(available_models)
        configured = set(cfg.models.explore) | set(cfg.models.exploit) | set(cfg.models.meta)
        for model in sorted(configured):
            if model not in avail:
                findings.append(LintFinding("error", "unknown_model", f"model {model!r} is not in Pi-Bolt's enabled/available models"))

    if "ask_user_question" not in cfg.worker.exclude_tools:
        findings.append(LintFinding("warning", "interactive_tool_allowed", "worker.exclude_tools should include 'ask_user_question'"))

    if cfg.outer_loop.max_strategy_lines > 200:
        findings.append(LintFinding("warning", "strategy_bloat_risk", "outer_loop.max_strategy_lines > 200 risks prompt bloat"))

    return findings


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _make_readonly(path: Path) -> None:
    mode = stat.S_IMODE(path.stat().st_mode)
    path.chmod(mode & ~0o222)


def pin_run_inputs(cfg: RsiConfig, root: Path | str, pinned_dir: Path | str) -> PinManifest:
    """Copy config + referee files into an immutable host-side directory and record SHA-256 digests."""
    root_path = Path(root).resolve()
    dest = Path(pinned_dir)
    if dest.exists():
        # Restore write bits before removing an old pin directory
        for p in sorted(dest.rglob("*"), reverse=True):
            try:
                p.chmod(p.stat().st_mode | 0o700)
            except OSError:
                pass
        shutil.rmtree(dest)
    dest.mkdir(parents=True, exist_ok=True)

    digests: dict[str, str] = {}

    # Pin manifest file
    cfg_dest = dest / cfg.config_path.name
    shutil.copy2(cfg.config_path, cfg_dest)
    digests[cfg.config_path.name] = _sha256_file(cfg_dest)
    _make_readonly(cfg_dest)

    # Pin referee/ directory if present, else the specific referee script
    ref_dir = root_path / "referee"
    if ref_dir.is_dir():
        dst_ref = dest / "referee"
        shutil.copytree(ref_dir, dst_ref, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        for f in sorted(dst_ref.rglob("*")):
            if f.is_file():
                rel = f.relative_to(dest).as_posix()
                digests[rel] = _sha256_file(f)
                _make_readonly(f)
    else:
        rel, script = _extract_local_script(cfg.referee.command, root_path)
        if script is not None and script.is_file():
            dst_script = dest / (rel or script.name)
            dst_script.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(script, dst_script)
            rel_key = dst_script.relative_to(dest).as_posix()
            digests[rel_key] = _sha256_file(dst_script)
            _make_readonly(dst_script)

    pin_file = dest / "pin.json"
    pin_file.write_text(json.dumps({
        "version": 1,
        "config_name": cfg.config_path.name,
        "digests": digests,
    }, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    _make_readonly(pin_file)

    return PinManifest(pinned_dir=dest, config_name=cfg.config_path.name, digests=digests)


def verify_pin(pinned_dir: Path | str) -> bool:
    """Verify every pinned file matches its recorded SHA-256 and no unexpected files exist."""
    dest = Path(pinned_dir)
    pin_file = dest / "pin.json"
    if not pin_file.is_file():
        return False
    try:
        meta = json.loads(pin_file.read_text(encoding="utf-8"))
        digests = meta["digests"]
        if not isinstance(digests, dict):
            return False
    except Exception:
        return False

    actual_files = {
        f.relative_to(dest).as_posix()
        for f in dest.rglob("*")
        if f.is_file() and f != pin_file
    }
    if actual_files != set(digests.keys()):
        return False
    for rel, expected in digests.items():
        if _sha256_file(dest / rel) != expected:
            return False
    return True


def project_data_dir(root: Path | str) -> Path:
    """Return host-side RSI data dir under HERDR_APP_HOME/data/orbit/rsi/<slug>-<hash>."""
    resolved = Path(root).resolve()
    herdr = Path(os.environ.get("HERDR_APP_HOME") or (Path.home() / ".config" / "herdr-app"))
    slug = re.sub(r"[^a-zA-Z0-9._-]+", "-", resolved.name).strip("-") or "project"
    digest = hashlib.sha256(str(resolved).encode("utf-8")).hexdigest()[:12]
    return herdr / "data" / "orbit" / "rsi" / f"{slug}-{digest}"


_DIFF_HEADER_RE = re.compile(r"^diff --git a/(.+?) b/(.+)$")


def validate_diff(diff_text: str, cfg: RsiConfig, worktree: Path | str | None = None) -> DiffCheck:
    """Enforce mutable_paths, immutable_paths, no symlinks/traversal, and diff size caps."""
    if not diff_text or not diff_text.strip():
        return DiffCheck(False, "empty_diff", "Worker produced an empty diff")

    files_ordered: list[str] = []
    seen_files: set[str] = set()
    added = 0
    deleted = 0
    in_hunk = False

    def record_path(raw: str) -> DiffCheck | None:
        if raw == "/dev/null":
            return None
        if _has_traversal(raw):
            return DiffCheck(False, "path_traversal", f"Diff path escapes repository: {raw}")
        norm = _normalize_rel(raw)
        for ip in cfg.project.immutable_paths:
            if glob_match(norm, ip):
                return DiffCheck(False, "immutable_path", f"Diff touches immutable path {norm!r} (matched {ip!r})")
        if not any(glob_match(norm, mp) for mp in cfg.project.mutable_paths):
            return DiffCheck(False, "outside_mutable", f"Diff touches path outside mutable_paths: {norm!r}")
        if norm not in seen_files:
            seen_files.add(norm)
            files_ordered.append(norm)
        return None

    for line in diff_text.splitlines():
        m = _DIFF_HEADER_RE.match(line)
        if m:
            in_hunk = False
            for path_part in (m.group(1), m.group(2)):
                err = record_path(path_part)
                if err is not None:
                    return err
            continue
        if line.startswith(("rename from ", "rename to ", "copy from ", "copy to ")):
            path_part = line.split(" ", 2)[2].strip()
            err = record_path(path_part)
            if err is not None:
                return err
            continue
        if line.startswith(("new file mode 120000", "new mode 120000", "old mode 120000", "deleted file mode 120000")):
            return DiffCheck(False, "symlink_blocked", "Symlink additions/modifications are forbidden in RSI patches")
        if line.startswith("@@ "):
            in_hunk = True
            continue
        if in_hunk:
            if line.startswith("+") and not line.startswith("+++ "):
                added += 1
            elif line.startswith("-") and not line.startswith("--- "):
                deleted += 1

    if not files_ordered:
        return DiffCheck(False, "empty_diff", "Diff contains no file headers")

    if worktree is not None:
        wt = Path(worktree).resolve()
        for rel in files_ordered:
            target = wt / rel
            if target.is_symlink():
                return DiffCheck(False, "symlink_blocked", f"Worktree file is a symlink: {rel}")

    if len(files_ordered) > cfg.project.max_files_changed:
        return DiffCheck(
            False, "too_many_files",
            f"Diff modifies {len(files_ordered)} files (limit {cfg.project.max_files_changed})",
            files=files_ordered, added=added, deleted=deleted,
        )

    total_changed = added + deleted
    if total_changed > cfg.project.max_diff_lines:
        return DiffCheck(
            False, "diff_too_large",
            f"Diff changes {total_changed} lines (limit {cfg.project.max_diff_lines})",
            files=files_ordered, added=added, deleted=deleted,
        )

    return DiffCheck(True, "ok", "Diff passed policy checks", files=files_ordered, added=added, deleted=deleted)
