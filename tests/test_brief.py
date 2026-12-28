"""Only temporary Pi-Bolt session folders and project metadata. Never consult a default folder."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

READER = Path(__file__).parents[1] / "mods/director/brief.py"


def brief(root, engine="pi-bolt", sid="test"):
    session = {"engine": engine, "session_id": sid}
    env = {**os.environ, "PI_CODING_AGENT_DIR": str(root / "agent")}
    proc = subprocess.run([sys.executable, "-I", str(READER), str(root), str(root), json.dumps(session)],
                          capture_output=True, check=True, timeout=5, env=env)
    return json.loads(proc.stdout)


def log(root, sid="test"):
    import re
    encoded = "--" + re.sub(r"[/\\:]", "-", str(root).strip("/")) + "--"
    path = root / "agent/sessions" / encoded / f"{sid}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def write(path, *entries):
    path.write_text("".join(json.dumps(entry) + "\n" for entry in entries))


def msg(role, content, timestamp=1700000000000):
    return {"type": "message", "message": {"role": role, "content": content, "timestamp": timestamp}}


def test_pi_bolt_text_only(tmp_path):
    write(log(tmp_path),
          msg("user", "Check the docs", 1767261600000),
          msg("assistant", [
              {"type": "thinking", "text": "hidden"}, {"type": "text", "text": "I checked."},
              {"type": "tool_use", "input": {"text": "hidden"}}]),
          msg("user", [{"type": "tool_result", "content": "hidden"}]),
          msg("user", "Director: the user answered D-1"),
          msg("user", "Director: event — hidden"),
          *(msg("user", f"You are the Director {intro} hidden") for intro in ("lead for", "tech lead of")),
          msg("user", "Bearer hidden"),
          msg("assistant", "api_key=hidden"),
          {"type": "session", "id": "test", "cwd": str(tmp_path)})
    assert brief(tmp_path)["turns"] == [
        {"role": "user", "text": "Check the docs", "at": "2026-01-01T10:00:00+00:00"},
        {"role": "assistant", "text": "I checked.", "at": "2023-11-14T22:13:20+00:00"}]


def test_pi_bolt_timestamped_filename_and_session_dir_env(tmp_path):
    import re
    encoded = "--" + re.sub(r"[/\\:]", "-", str(tmp_path).strip("/")) + "--"
    custom = tmp_path / "custom-sessions"
    path = custom / encoded / "2026-12-17T08-00-00-000Z_abc123.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    write(path, msg("user", "Custom dir turn", 1767261600000))
    session = {"engine": "pi-bolt", "session_id": "abc123"}
    env = {**os.environ, "PI_CODING_AGENT_SESSION_DIR": str(custom)}
    proc = subprocess.run([sys.executable, "-I", str(READER), str(tmp_path), str(tmp_path), json.dumps(session)],
                          capture_output=True, check=True, timeout=5, env=env)
    data = json.loads(proc.stdout)
    assert data["turns"] == [{"role": "user", "text": "Custom dir turn", "at": "2026-01-01T10:00:00+00:00"}]


def test_unknown_engine_and_missing_session(tmp_path):
    assert not brief(tmp_path, "claude").get("turns")
    assert not brief(tmp_path).get("turns")


@pytest.mark.parametrize("engine", ["pi-bolt"])
def test_missing_invalid_huge_and_partial(tmp_path, engine):
    assert not brief(tmp_path, engine).get("turns")
    path = log(tmp_path)
    path.write_text("bad\nnull\n[]\n")
    assert not brief(tmp_path, engine).get("turns")
    with path.open("ab") as stream:
        stream.seek(80_000_000)
        stream.write(b'bad\xff\n[]\n')
        for n in range(10):
            text = str(n) + " hello" * 130
            stream.write(json.dumps(msg("user", text)).encode() + b"\n")
        stream.write(b'{"unfinished":')
    turns = brief(tmp_path, engine)["turns"]
    assert [t["text"][0] for t in turns] == list("456789")
    assert all(len(t["text"]) == 480 for t in turns)
    assert not brief(tmp_path, engine, "../test").get("turns")


def test_handoff_and_latest_report_are_independent_and_bounded(tmp_path):
    meta = tmp_path / ".director"
    for slug in ("old", "new"):
        path = meta / "runs" / slug / "report.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"checks": [{"cmd": "hidden", "exit": 0}, {"exit": 1, "note": "hidden"}]}))
        os.utime(path, (10, 10) if slug == "old" else (20, 20))
    handoff = meta / "lead-state.md"
    handoff.write_text("updated_at: today\nengine: pi-bolt\n\nReview tomorrow")
    data = brief(tmp_path)
    assert data["handoff"]["text"] == "Review tomorrow"
    assert data["checks"] == {"at": 20000, "passed": 1, "failed": 1, "unknown": 0, "slug": "new"}
    path.write_text("{bad")
    handoff.unlink()
    handoff.symlink_to(path)
    assert not brief(tmp_path).get("handoff")
    assert not brief(tmp_path).get("checks")


def test_never_follow_links_or_display_injected_prompts(tmp_path):
    path = log(tmp_path)
    write(path, msg("user", "You are the Director lead for /repo."),
          msg("user", "<environment_context>hidden</environment_context>"),
          msg("assistant", "Access token is hidden"))
    assert not brief(tmp_path).get("turns")
    real = path.parent.rename(tmp_path / "elsewhere")
    write(real / path.name, msg("user", "hidden"))
    path.parent.symlink_to(real)
    assert not brief(tmp_path).get("turns")
