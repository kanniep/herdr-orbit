import json
import os
from pathlib import Path
import runpy
import subprocess
import sys

DEV_PATH = Path(__file__).resolve().parents[1] / "mods/orbit/bin/orbit-dev"
DEV = runpy.run_path(str(DEV_PATH))


def make_shell(tmp_path: Path, body: str, name: str = "fake-sh") -> Path:
    sh = tmp_path / name
    sh.write_text(f"#!/usr/bin/env bash\n{body}\n")
    sh.chmod(0o755)
    return sh


def test_load_shell_env_imports_missing_vars_ignores_banners_and_preserves_overrides(tmp_path, monkeypatch):
    sh = make_shell(
        tmp_path,
        """
echo "welcome banner with noise"
export HWC_API_KEY="from-shell"
export MULTILINE_VAR=$'line1\nline2'
export EXPLICIT_OVERRIDE="from-shell"
export HOME="/wrong/home"
export ORBIT_CUSTOM="from-shell"
export HC_TERMINAL_ID="wrong-id"
export PI_SAWTOOTH_MEMORY_DIR="/wrong/mem"
export PATH="/opt/homebrew/bin:/tmp/custom-shell-bin:/usr/bin:/bin"
cmd=""
while [ $# -gt 0 ]; do
  case "$1" in
    -ilc) cmd="$2"; shift 2 ;;
    *) shift ;;
  esac
done
eval "$cmd"
echo "trailing banner"
""",
    )
    monkeypatch.setenv("SHELL", str(sh))
    monkeypatch.delenv("ORBIT_NO_SHELL_ENV", raising=False)
    monkeypatch.delenv("HWC_API_KEY", raising=False)
    monkeypatch.delenv("MULTILINE_VAR", raising=False)
    monkeypatch.delenv("ORBIT_CUSTOM", raising=False)
    monkeypatch.delenv("PI_SAWTOOTH_MEMORY_DIR", raising=False)
    monkeypatch.setenv("EXPLICIT_OVERRIDE", "keep-me")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("HC_TERMINAL_ID", "real-id")
    monkeypatch.setenv("PATH", "/mod/bin:/tmp/test-bin:/usr/bin:/bin")

    applied = DEV["load_shell_env"](prefix_count=1)

    assert os.environ["HWC_API_KEY"] == "from-shell"
    assert os.environ["MULTILINE_VAR"] == "line1\nline2"
    assert os.environ["EXPLICIT_OVERRIDE"] == "keep-me"
    assert os.environ["HOME"] == str(tmp_path)
    assert "ORBIT_CUSTOM" not in os.environ
    assert os.environ["HC_TERMINAL_ID"] == "real-id"
    assert "PI_SAWTOOTH_MEMORY_DIR" not in os.environ
    assert applied["HWC_API_KEY"] == "from-shell"
    assert "EXPLICIT_OVERRIDE" not in applied
    # New shell PATH entries go before /usr/bin, while mod/bin and existing custom test bins stay ahead.
    assert os.environ["PATH"] == "/mod/bin:/tmp/test-bin:/opt/homebrew/bin:/tmp/custom-shell-bin:/usr/bin:/bin"


def test_load_shell_env_merges_homebrew_before_system_path_on_minimal_env(tmp_path, monkeypatch):
    sh = make_shell(
        tmp_path,
        """
export PATH="/opt/homebrew/bin:/Users/me/.local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
eval "$2"
""",
    )
    monkeypatch.setenv("SHELL", str(sh))
    monkeypatch.delenv("ORBIT_NO_SHELL_ENV", raising=False)
    monkeypatch.setenv("PATH", "/mod/bin:/usr/bin:/bin:/usr/sbin:/sbin")
    DEV["load_shell_env"](prefix_count=1)
    assert os.environ["PATH"] == "/mod/bin:/opt/homebrew/bin:/Users/me/.local/bin:/usr/bin:/bin:/usr/sbin:/sbin"


def test_load_shell_env_fails_open_on_timeout_error_and_opt_out(tmp_path, monkeypatch):
    slow = make_shell(tmp_path, "sleep 5", "slow-sh")
    monkeypatch.setenv("SHELL", str(slow))
    monkeypatch.delenv("ORBIT_NO_SHELL_ENV", raising=False)
    monkeypatch.delenv("NEVER_SET_1", raising=False)
    assert DEV["load_shell_env"](timeout=0.1) == {}
    assert "NEVER_SET_1" not in os.environ

    broken = make_shell(tmp_path, "echo oops; exit 1", "broken-sh")
    monkeypatch.setenv("SHELL", str(broken))
    assert DEV["load_shell_env"](timeout=1.0) == {}

    good = make_shell(tmp_path, 'export SHOULD_NOT_LOAD=1; eval "$2"', "good-sh")
    monkeypatch.setenv("SHELL", str(good))
    monkeypatch.setenv("ORBIT_NO_SHELL_ENV", "1")
    assert DEV["load_shell_env"](timeout=1.0) == {}
    assert "SHOULD_NOT_LOAD" not in os.environ

    monkeypatch.delenv("ORBIT_NO_SHELL_ENV", raising=False)
    monkeypatch.setenv("SHELL", "/usr/bin/true")
    assert DEV["load_shell_env"](timeout=1.0) == {}


def test_dev_feed_inherits_login_shell_env(tmp_path):
    sh = make_shell(
        tmp_path,
        """
echo "banner"
export FEED_TEST_KEY="hello-dev"
export EXPLICIT_KEY="from-shell"
export PATH="/opt/homebrew/bin:/usr/bin:/bin"
eval "$2"
""",
    )
    probe = "import json,os;print(json.dumps({'k':os.environ.get('FEED_TEST_KEY'),'e':os.environ.get('EXPLICIT_KEY'),'p':os.environ.get('PATH')}))"
    env = {
        "HOME": str(tmp_path),
        "SHELL": str(sh),
        "PATH": "/usr/bin:/bin",
        "EXPLICIT_KEY": "caller-wins",
        "PI_SAWTOOTH_MEMORY_DISABLE": "1",
    }
    res = subprocess.run(
        [sys.executable, str(DEV_PATH), "_feed", "pi-bolt", sys.executable, "-c", probe],
        cwd=tmp_path,
        env=env,
        text=True,
        capture_output=True,
        check=True,
    )
    data = json.loads(res.stdout.strip())
    assert data["k"] == "hello-dev"
    assert data["e"] == "caller-wins"
    parts = data["p"].split(os.pathsep)
    assert parts[0] == str(DEV_PATH.parent)
    assert parts.index("/opt/homebrew/bin") < parts.index("/usr/bin")
