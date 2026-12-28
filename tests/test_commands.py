"""The shell and mod run the same scripts, with isolated settings and no Herdr connection."""
import os
from pathlib import Path
import subprocess
import sys

import pytest

BIN = Path(__file__).parents[1] / "mods/director/bin"


def run(home, name, *args, python=False, **overrides):
    env = dict(HOME=str(home), HERDR_APP_HOME=str(home / "app"), PATH=os.environ["PATH"], **overrides)
    command = [sys.executable, BIN / name] if python else [BIN / name]
    return subprocess.run([*command, *args], env=env, cwd=home, input="{}", text=True,
                          capture_output=True, timeout=10)


TOOLS = ("dev", "github", "issue", "open", "restart-lead", "rsi", "status", "ticket", "update", "watch")


def test_standalone_source_commands_and_skills():
    scripts = {p for p in BIN.iterdir() if p.is_file() or p.is_symlink()}
    assert scripts == {BIN / ("director-" + name) for name in TOOLS}
    for path in scripts:
        assert not path.is_symlink() and os.access(path, os.X_OK)
        assert path.read_bytes().startswith(b"#!/usr/bin/env python3\n")
    root = BIN.parents[2]
    assert [p for p in (root / "mods").iterdir() if p.is_dir()] == [root / "mods/director"]
    assert not (root / "skill").exists()


@pytest.mark.parametrize("tool", TOOLS)
def test_help_and_exit_codes(tmp_path, tool):
    # director-github groups all invalid input under exit 1, including parser errors.
    for flag, code in [("--help", 0), ("--invalid", 1 if tool == "github" else 2)]:
        results = [run(tmp_path, "director-" + tool, flag, python=py) for py in (True, False)]
        assert [r.returncode for r in results] == [code, code]
        for field in ("stdout", "stderr"):
            a, b = [getattr(r, field) for r in results]
            assert a.split() == b.split()


@pytest.mark.parametrize("args", [("ticket", "list", "--json"), ("dev", "decisions", "--json"),
                                  ("dev", "name", "t-100"), ("update", "changelog")])
def test_same_data_and_output(tmp_path, args):
    results = [run(tmp_path, "director-" + args[0], *args[1:], python=py) for py in (True, False)]
    assert all(r.returncode == 0 for r in results)
    assert results[0].stdout == results[1].stdout and results[0].stderr == results[1].stderr


@pytest.mark.parametrize("value", ["", "1"])
def test_debug_preserves_stdout(tmp_path, value):
    r = run(tmp_path, "director-ticket", "list", "--json", DIRECTOR_DEBUG=value)
    assert r.returncode == 0 and not r.stderr and r.stdout.strip() == "[]"
