"""Small, read-only projection of local lead files for the Director Brief."""
import json
import os
from pathlib import Path
import re
import runpy
import stat
import sys

DATA = Path(os.environ.get("HERDR_APP_HOME") or Path.home() / ".config/herdr-app") / "data/director"
HELPER = DATA / "migration/runtime.py"
runtime = runpy.run_path(str(HELPER)) if HELPER.is_file() else {}

TAIL = 1024 * 1024
LINE = 128 * 1024
SECRET = re.compile(
    r"(?i)private key|password|passwd|secret|api[_ -]?key|access[_ -]?key|credentials?|"
    r"token\s*[:=]|(?:access|auth|refresh)[_ -]?token|bearer\s+|authorization:|cookie:|://[^\s/]+@|"
    r"\b(?:sk-|gh[pousr]_|github_pat_|xox[baprs]-|AKIA|AIza|eyJ[\w-]+\.)|[A-Za-z0-9_+/=-]{44,}"
)


def plain(text, limit):
    if not isinstance(text, str) or SECRET.search(text):
        return ""
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def regular(root, path):
    """Pin each directory. A checkout can replace files or links between polls."""
    parent = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for name in path.relative_to(root).parts[:-1]:
            child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
            os.close(parent)
            parent = child
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    finally:
        os.close(parent)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise ValueError()
    return os.fdopen(fd, "rb")


def read(root, path, limit):
    with regular(root, path) as stream:
        info = os.fstat(stream.fileno())
        if info.st_size > limit:
            raise ValueError()
        return stream.read(limit).decode(), int(info.st_mtime * 1000)


def _iso(ms):
    if not isinstance(ms, (int, float)):
        return None
    from datetime import datetime, timezone
    return datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat()


def message(entry):
    if not isinstance(entry, dict) or entry.get("type") != "message":
        return
    msg = entry.get("message")
    if not isinstance(msg, dict):
        return
    role = msg.get("role")
    if role not in ("user", "assistant"):
        return
    content = msg.get("content")
    if isinstance(content, list):
        if role == "user" and any(isinstance(b, dict) and b.get("type") in ("tool_result", "toolResult") for b in content):
            return
        content = " ".join(b["text"] for b in content if isinstance(b, dict)
                           and b.get("type") == "text" and isinstance(b.get("text"), str))
    if not isinstance(content, str):
        return
    text = plain(content, 480)
    if runtime and runtime["historical_message"](text):
        return
    if not text or text.startswith(("<", "# AGENTS.md", "Director:", "[Request interrupted",
                                    "You are the Director lead for ", "You are the Director tech lead of ")):
        return
    stamp = _iso(msg.get("timestamp"))
    return {"role": role, "text": text, "at": stamp}


def transcript(session, cwd):
    sid = session.get("session_id") or ""
    if not sid or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", sid):
        return []
    env_session_dir = os.environ.get("PI_CODING_AGENT_SESSION_DIR")
    if env_session_dir:
        root = Path(env_session_dir).expanduser().resolve()
    else:
        agent = Path(os.environ.get("PI_CODING_AGENT_DIR") or Path.home() / ".pi" / "agent").expanduser()
        root = agent.resolve() / "sessions"
    encoded = "--" + re.sub(r"[/\\:]", "-", cwd.strip("/")) + "--"
    cwd_dir = root / encoded
    path = cwd_dir / (sid + ".jsonl")
    if not path.is_file() and cwd_dir.is_dir():
        in_cwd = [p for p in cwd_dir.glob(f"*_{sid}.jsonl") if p.is_file()]
        if len(in_cwd) == 1:
            path = in_cwd[0]
    if not path.is_file():
        matches = [p for p in root.rglob(f"*{sid}*.jsonl") if p.is_file()] if root.is_dir() else []
        if len(matches) != 1:
            return []
        path = matches[0]
    turns = []
    with regular(root, path) as stream:
        size = os.fstat(stream.fileno()).st_size
        start = max(0, size - TAIL)
        stream.seek(max(0, start - 1))
        lines = stream.read(TAIL + 1).split(b"\n")
        for line in reversed(lines[1:] if start else lines):
            if not line or len(line) > LINE:
                continue
            try:
                entry = json.loads(line)
            except (ValueError, RecursionError):
                continue
            turn = message(entry)
            if turn and (not turns or (turn["role"], turn["text"]) != (turns[-1]["role"], turns[-1]["text"])):
                turns.append(turn)
                if len(turns) == 6:
                    break
    return turns[::-1]


def last_checks(meta):
    runs = meta / "runs"
    if runs.is_symlink():
        return
    latest = None
    for folder in runs.iterdir():
        if folder.is_symlink() or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]*", folder.name):
            continue
        path = folder / "report.json"
        try:
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode):
                continue
            stamp = info.st_mtime
        except OSError:
            continue
        if not latest or stamp > latest[0]:
            latest = stamp, path
    if not latest:
        return
    _, path = latest
    body, at = read(meta.parent, path, 256 * 1024)
    checks = json.loads(body).get("checks")
    if not isinstance(checks, list):
        return
    # Commands, notes and logs can contain credentials. Only return numeric evidence.
    exits = [c["exit"] for c in checks if isinstance(c, dict) and type(c.get("exit")) is int]
    if exits:
        return {"slug": path.parent.name, "at": at, "passed": exits.count(0),
                "failed": len(exits) - exits.count(0), "unknown": len(checks) - len(exits)}


def snapshot(root, cwd, session):
    if runtime:
        runtime["migrate"](DATA.parents[1], Path(root))
    meta = Path(root) / ".director"
    result = {}
    errors = (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError)
    if session:
        try:
            result["turns"] = transcript(session, cwd)
        except errors:
            pass
    if not meta.is_symlink():
        try:
            path = meta / "lead-state.md"
            body, at = read(meta.parent, path, 8192)
            result["handoff"] = {"text": plain(re.sub(r"^updated_at: .*\nengine: .*\n\n", "", body), 640),
                                 "at": at}
        except errors:
            pass
        try:
            result["checks"] = last_checks(meta)
        except errors:
            pass
    return result


if __name__ == "__main__":
    print(json.dumps(snapshot(sys.argv[1], sys.argv[2], json.loads(sys.argv[3]))))
