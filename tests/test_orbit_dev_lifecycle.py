"""Lifecycle tests of bin/orbit-dev: start, ask, wait, reply, run, caps, inbox, away, investigations."""
from concurrent.futures import ThreadPoolExecutor
import importlib.machinery
import importlib.util
import json
import os
import shlex
import stat
import subprocess
import sys
import threading
from threading import Barrier, Event
import time
import types
from pathlib import Path
from types import SimpleNamespace

import pytest

_PATH = Path(__file__).resolve().parent.parent / "mods" / "orbit" / "bin" / "orbit-dev"
_loader = importlib.machinery.SourceFileLoader("orbit_dev_lc", str(_PATH))
_spec_mod = importlib.util.spec_from_loader("orbit_dev_lc", _loader)
cd = importlib.util.module_from_spec(_spec_mod)
sys.modules["orbit_dev_lc"] = cd
_loader.exec_module(cd)


def _git(*args, cwd):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def _dev_argv(run, engine="pi-bolt"):
    tail = run[run.index("--") + 1:]
    assert tail[:4] == [sys.executable, str(_PATH.resolve()), "_feed", engine]
    return tail[4:]


def _spec(engine="pi-bolt", **kw):
    return cd.DevSpec(engine="pi-bolt", base=kw.pop("base", ["pi-bolt"]), **kw)


@pytest.fixture
def settings(tmp_path, monkeypatch):
    root = tmp_path / "app"
    root.mkdir(parents=True)
    monkeypatch.setattr(cd, "CONFIG", tmp_path / "config.json")
    monkeypatch.setattr(cd, "STATE", tmp_path / "state.json")
    monkeypatch.setattr(cd, "SETTINGS_DIR", tmp_path)
    monkeypatch.setenv("PI_CODING_AGENT_DIR", str(tmp_path / "pi-agent"))
    for key in ("ORBIT_PI_BOLT", "HC_TERMINAL_ID", "HERDR_APP_HOME"):
        monkeypatch.delenv(key, raising=False)

    def write(config=None, state=None):
        if config is not None:
            cd.CONFIG.write_text(json.dumps(config))
        if state is not None:
            cd.STATE.write_text(json.dumps(state))

    return SimpleNamespace(write=write, root=str(root.resolve()), tmp=tmp_path)


# ---------------------------------------------------------------- fake hc


class FakeHC:
    """Answers the hc commands orbit-dev runs; `get` replays a list of terminal states."""

    def __init__(self, states, screen="line\n" * 3 + "Do you want to run rm -rf build? (y/n)"):
        self.states = list(states)  # each: None (gone), "starting", or (state, turn)
        self.current = self.states[0] if self.states else None
        self.screen = screen
        self.cwd = None
        self.name = "dr-x"
        self.labels = {}
        self.address = "t9"
        self.live = True
        self.peers = {}
        self.fail_read = False
        self.calls = []
        self.fail_send = []  # stderr texts of failing sends, consumed in order
        self.slow_send = []  # sends that time out, consumed in order: True, or a callable run first (it landed)
        self.send_timeouts = []

    def info(self):
        if self.states:
            self.current = self.states.pop(0)
        cur = self.current
        if cur is None:
            return None
        base = {"state": "live" if self.live else "exited", "name": self.name, "address": self.address,
                "labels": self.labels.copy()}
        if self.cwd:
            base["cwd"] = self.cwd
        if cur == "starting":
            return base
        return {**base, "status": {"state": cur[0]}, "turn": cur[1]}

    def launched(self, argv):
        self.cwd = argv[argv.index("--cwd") + 1]
        self.name = argv[argv.index("--name") + 1]
        self.labels = dict(argv[i + 1].split("=", 1) for i, word in enumerate(argv) if word == "--label")
        self.live = True

    def __call__(self, argv, **_kw):
        assert argv[0] == "hc", argv
        self.calls.append(argv)
        out, code, err = "", 0, ""
        if argv[1] == "ls":
            out = json.dumps({"terminals": [{"name": name} for name in self.peers]})
        elif argv[1] == "get":
            info = self.peers[argv[2]] if argv[2] in self.peers else self.info()
            if argv[2] in self.peers:
                info.setdefault("name", argv[2])
                info["labels"].setdefault("orbit.slug", argv[2][3:])
            out, code = (json.dumps(info), 0) if info else ("", 3)
        elif argv[1] == "label" and self.address in argv:
            key, value = argv[-1].split("=", 1)
            self.labels[key] = value
        elif argv[1] == "run":
            self.launched(argv)
        elif argv[1] == "read":
            out, code = ("", 1) if self.fail_read else (self.screen, 0)
        elif argv[1] == "send":
            self.send_timeouts.append(_kw.get("timeout"))
            if self.slow_send:
                effect = self.slow_send.pop(0)
                if callable(effect):
                    effect()
                raise subprocess.TimeoutExpired(argv, _kw.get("timeout"))
            if self.fail_send:
                code, err = 9, self.fail_send.pop(0)
        return subprocess.CompletedProcess(argv, code, out, err)

    def sent(self, cmd):
        return [c for c in self.calls if c[1] == cmd]


@pytest.fixture
def fake(monkeypatch, tmp_path):
    """Install a FakeHC and a virtual clock (sleep advances it)."""
    monkeypatch.setattr(cd, "SETTINGS_DIR", tmp_path / "private")
    monkeypatch.chdir(tmp_path)
    run = subprocess.run
    clock = {"t": 0.0}
    # Keep real deadlines for the migration helper and other threads.
    monkeypatch.setattr(cd, "time", types.SimpleNamespace(**vars(cd.time)))
    monkeypatch.setattr(cd.time, "sleep", lambda s: clock.__setitem__("t", clock["t"] + s))
    monkeypatch.setattr(cd.time, "monotonic", lambda: clock["t"])

    def install(states, **kw):
        hc = FakeHC(states, **kw)
        hc.launched(cd.run_args("x", str(tmp_path), _spec("pi-bolt"), "Task", str(tmp_path)))

        def dispatch(argv, **kwargs):
            if argv[:2] == ["python3", str(_PATH.with_name("orbit-watch"))]:
                assert argv[argv.index("--data") + 1] == str(tmp_path / "private")
                return run(argv, **kwargs)
            if argv[:2] == ["python3", str(_PATH.with_name("orbit-ticket"))]:
                assert Path(argv[argv.index("--root") + 1]).resolve().is_relative_to(tmp_path.resolve())
                return run(argv, **kwargs)
            return (run if argv[0] == "git" else hc)(argv, **kwargs)

        monkeypatch.setattr(cd.subprocess, "run", dispatch)
        return hc
    return install


def _brief(tmp_path):
    p = tmp_path / "brief.md"
    p.write_text("# Task\ndo it\n")
    return str(p)


def test_ask_ok_when_turn_moves(fake, tmp_path, monkeypatch):
    """ask removes a stale output, sends one line pointing at the brief, returns 0 once the turn counter moves."""
    hc = fake([("idle", 2), ("working", 2), ("working", 2), ("idle", 3)])
    out = tmp_path / "out.json"
    out.write_text("stale")

    run = cd.subprocess.run

    def dev_writes_output(argv, **kw):
        if argv[1] == "send":
            assert not out.exists()  # the stale file was removed before the send
            out.write_text("{}")
        return run(argv, **kw)
    monkeypatch.setattr(cd.subprocess, "run", dev_writes_output)
    assert cd.ask("x", _brief(tmp_path), expect=str(out)) == 0
    (send,) = hc.sent("send")
    assert send[:4] == ["hc", "send", "--json", "t9"] and "brief.md" in send[4]
    assert not hc.states  # it polled until the counter moved


def test_ask_waits_past_idle_before_the_turn_starts(fake, tmp_path):
    """Right after the send the dev may still look idle on the old turn: that is not the end."""
    hc = fake([("idle", 2), ("idle", 2), ("working", 2), ("idle", 3)])
    assert cd.ask("x", _brief(tmp_path)) == 0
    assert not hc.states


def test_ask_missing_output_is_1(fake, tmp_path):
    """The turn ended but the expected file is missing: 1 (a stale file was removed first)."""
    fake([("idle", 0), ("idle", 1)])
    out = tmp_path / "out.json"
    out.write_text("stale")
    assert cd.ask("x", _brief(tmp_path), expect=str(out)) == 1
    assert not out.exists()
    assert [p.read_text() for p in tmp_path.glob(".orbit-previous-*")] == ["stale"]


@pytest.mark.parametrize("cmd", ["ask", "run", "reply", "wait", "wait-idle"])
def test_missing_report_on_paused_ticket_keeps_dev(fake, settings, tmp_path, capsys, cmd, monkeypatch):
    """Look up the original dev slug in the main checkout even from a linked worktree."""
    repo = tmp_path / "main"
    work = tmp_path / "work"
    _git("init", "-q", str(repo), cwd=tmp_path)
    _git("-c", "user.email=a@b", "-c", "user.name=a", "commit", "-qm", "base", "--allow-empty", cwd=repo)
    _git("worktree", "add", "-q", "--detach", str(work), cwd=repo)
    name = "long-dev-" + "x" * 20
    paused = {"id": "T-7", "dev": name, "assignee": "dev", "status": "doing", "paused_at": "2026-12-17T12:00:00Z"}
    (repo / ".orbit").mkdir()
    (repo / ".orbit/tickets.json").write_text(json.dumps({"version": 1, "next": 8, "tickets": [paused]}))
    args = [cmd.split("-")[0], name, "--expect", str(tmp_path / "report.json")]
    states = [("working", 0), ("idle", 1)]
    if cmd == "wait-idle":
        states = [("idle", 1)]
    if cmd in ("ask", "run", "reply"):
        args.extend(["--file", _brief(tmp_path)])
        states.insert(0, ("idle", 0))
    if cmd == "run":
        args.extend(["--cwd", str(work)])
        states[:0] = [None, ("idle", 0)]
    hc = fake(states)
    if cmd != "run":
        monkeypatch.chdir(work)
        hc.launched(cd.run_args(name, str(work), _spec("pi-bolt"), "Task", str(repo)))
    assert cd.main(args) == 5
    assert json.loads((repo / ".orbit/tickets.json").read_text())["tickets"] == [paused]
    assert capsys.readouterr().err == f"orbit-dev: (Dev #1 · {name}) paused by the user (T-7); the dev is kept\n"
    assert not hc.states and not hc.sent("kill") and not hc.sent("rm") and not hc.sent("read")


@pytest.mark.parametrize("changes", [{"status": "done"}, {"dev": "other"}, {"paused_at": None}])
def test_run_unrelated_pause_missing_report_keeps_dev(fake, settings, tmp_path, changes):
    ticket = {"id": "T-1", "dev": "x", "status": "doing", "paused_at": "2026-12-17T12:00:00Z", **changes}
    (tmp_path / ".orbit").mkdir()
    (tmp_path / ".orbit/tickets.json").write_text(json.dumps({"version": 1, "next": 2, "tickets": [ticket]}))
    hc = fake([("idle", 0), ("idle", 0), ("idle", 1)])
    assert cd.main(["run", "x", "--cwd", str(tmp_path), "--file", _brief(tmp_path),
                    "--expect", str(tmp_path / "out")]) == 1
    assert not hc.sent("kill") and not hc.sent("rm")


def test_pause_only_changes_missing_report_after_turn(fake, tmp_path, monkeypatch):
    """The terminal's project label still applies when the dev has changed directories."""
    project = tmp_path / "project"
    (project / ".orbit").mkdir(parents=True)
    ticket = {"id": "T-1", "dev": "x", "status": "todo", "paused_at": "2026-12-17T12:00:00Z"}
    (project / ".orbit/tickets.json").write_text(json.dumps({"version": 1, "next": 2, "tickets": [ticket]}))
    hc = fake([("idle", 1)])
    info = hc.info()
    monkeypatch.chdir(project)
    info["labels"]["orbit.project"] = str(project)
    monkeypatch.setattr(hc, "info", lambda: info)
    out = tmp_path / "report.json"
    assert cd.wait("x") == 0
    assert cd.wait("x", expect=str(out)) == 5
    out.write_text("{}")
    assert cd.wait("x", expect=str(out)) == 0
    out.unlink()
    info["status"]["state"] = "blocked"
    assert cd.wait("x", expect=str(out)) == 3


def test_ask_blocked_prints_screen(fake, tmp_path, caplog):
    """A dev that blocks mid-turn: exit 3, its last screen lines on stderr, log saved."""
    fake([("idle", 0), ("working", 0), ("blocked", 0)])
    logf = tmp_path / "logs" / "dev.log"
    with caplog.at_level("ERROR", logger="orbit-dev"):
        assert cd.ask("x", _brief(tmp_path), log_path=str(logf)) == 3
    assert "rm -rf build" in caplog.text and "orbit-dev reply x" in caplog.text
    assert logf.read_text().endswith("(y/n)")


def test_ask_already_blocked_does_not_send(fake, tmp_path):
    """ask on a blocked dev reports it (3) instead of typing over its question."""
    hc = fake([("blocked", 0)])
    assert cd.ask("x", _brief(tmp_path)) == 3
    assert not hc.sent("send")


def test_ask_error_state_is_3(fake, tmp_path):
    """An agent in error needs the lead too: 3."""
    fake([("idle", 0), ("error", 0)])
    assert cd.ask("x", _brief(tmp_path)) == 3


def test_ask_gone_and_timeout(fake, tmp_path):
    """Gone before or during the turn: 4; still working after the timeout: 2."""
    fake([None])
    assert cd.ask("x", _brief(tmp_path)) == 4
    fake([("idle", 0), None])
    assert cd.ask("x", _brief(tmp_path)) == 4
    fake([("idle", 0), ("working", 0)])
    assert cd.ask("x", _brief(tmp_path), timeout=10) == 2


def test_ask_quiet_fallback(fake, tmp_path):
    """An idle dev whose counter never moves is finished after QUIET_S."""
    fake([("idle", 5)])
    assert cd.ask("x", _brief(tmp_path), timeout=600) == 0


def test_ask_retries_while_starting(fake, tmp_path):
    """hc refuses sends while the agent screen settles: retried."""
    hc = fake([("idle", 0), ("idle", 1)])
    hc.fail_send = ["error: still starting", "error: still starting"]
    assert cd.ask("x", _brief(tmp_path)) == 0
    assert len(hc.sent("send")) == 3


EMPTY_PROMPT = "OpenAI Codex\n\n› \n\n  ? for shortcuts"


def test_send_timeout_resends_to_an_empty_prompt(fake, tmp_path):
    """A timed-out send to a dev that stays idle on the same turn with an empty prompt is sent again."""
    hc = fake([("idle", 0), ("idle", 0), ("idle", 1)], screen=EMPTY_PROMPT)
    hc.slow_send = [True]
    assert cd.ask("x", _brief(tmp_path)) == 0
    first, second = hc.sent("send")
    assert first == second and "brief.md" in first[-1]
    assert hc.send_timeouts == [cd.SEND_TIMEOUT_S] * 2 and len(hc.sent("read")) == 1


def test_send_timeout_that_landed_is_not_resent(fake, tmp_path):
    """The dev started working (or its turn moved) after the timed-out send: the brief arrived."""
    for after in [("working", 0), ("idle", 1), ("blocked", 0)]:
        hc = fake([("idle", 0), after, after if after[0] == "blocked" else ("idle", 1)], screen=EMPTY_PROMPT)
        hc.slow_send = [True]
        assert cd.ask("x", _brief(tmp_path)) == (3 if after[0] == "blocked" else 0)
        assert len(hc.sent("send")) == 1


def test_send_timeout_with_text_in_prompt_is_not_resent(fake, tmp_path, caplog):
    """The pasted brief is visible but the agent never started: no second paste, a clear error, exit 1."""
    hc = fake([("idle", 0)], screen=EMPTY_PROMPT)
    brief = _brief(tmp_path)
    hc.slow_send = [lambda: setattr(hc, "screen", hc.screen.replace("› ", f"› Read the file {brief} and follow"))]
    assert cd.main(["ask", "x", "--file", brief]) == 1
    assert len(hc.sent("send")) == 1 and len(hc.sent("read")) == len(cd.SEND_CHECK_WAITS)
    assert "the text is in t9's prompt" in caplog.text


def test_send_timeout_seen_pasted_then_gone_is_not_resent(fake, tmp_path, monkeypatch):
    hc = fake([("idle", 0)], screen=EMPTY_PROMPT)
    brief = _brief(tmp_path)
    screens = iter([f"› Read the file {brief}", EMPTY_PROMPT])
    run = cd.subprocess.run

    def reads(argv, **kw):
        if argv[1] == "read":
            hc.screen = next(screens)
        return run(argv, **kw)
    monkeypatch.setattr(cd.subprocess, "run", reads)
    hc.slow_send = [True]
    assert cd.main(["ask", "x", "--file", brief]) == 1
    assert len(hc.sent("send")) == 1


def test_send_timeouts_are_bounded(fake, tmp_path, caplog):
    """Three timed-out sends to an empty prompt: exit 1 with a clear error, in under 30 seconds."""
    hc = fake([("idle", 0)], screen=EMPTY_PROMPT)
    hc.slow_send = [True] * 5
    began = cd.time.monotonic()
    assert cd.main(["ask", "x", "--file", _brief(tmp_path)]) == 1
    assert len(hc.sent("send")) == len(cd.SEND_CHECK_WAITS) == 3
    assert cd.time.monotonic() - began + 3 * cd.SEND_TIMEOUT_S < 30
    assert "hc send timed out 3 times: t9 never received the text" in caplog.text


@pytest.mark.parametrize("trouble", ["read", "empty", "starting"])
def test_send_timeout_unverifiable_is_not_resent(fake, tmp_path, caplog, trouble):
    hc = fake([("idle", 0), "starting" if trouble == "starting" else ("idle", 0)], screen=EMPTY_PROMPT)
    hc.fail_read = trouble == "read"
    if trouble == "empty":
        hc.screen = ""
    hc.slow_send = [True]
    assert cd.main(["ask", "x", "--file", _brief(tmp_path)]) == 1
    assert len(hc.sent("send")) == 1
    assert "t9 cannot be checked" in caplog.text


def test_run_retries_its_first_brief(fake, settings, tmp_path):
    """run: Codex reported ready but did not take the first paste in time."""
    hc = fake([None, ("idle", 0), ("idle", 0), ("idle", 0), ("done", 1)], screen=EMPTY_PROMPT)
    hc.slow_send = [True]
    assert cd.main(["run", "x", "--cwd", str(tmp_path), "--file", _brief(tmp_path), "--keep"]) == 0
    assert len(hc.sent("send")) == 2


def test_reply_file_retries_but_forced_reply_does_not(fake, tmp_path, caplog):
    """reply --file to an idle dev shares the retry; typing into a blocked dev is never repeated."""
    answer = tmp_path / "answer.md"
    answer.write_text("use B")
    hc = fake([("idle", 0), ("idle", 0), ("idle", 1)], screen=EMPTY_PROMPT)
    hc.slow_send = [True]
    assert cd.main(["reply", "x", "--file", str(answer)]) == 0
    assert len(hc.sent("send")) == 2
    hc = fake([("blocked", 0)], screen=EMPTY_PROMPT)
    hc.slow_send = [True]
    assert cd.main(["reply", "x", "y"]) == 1
    assert hc.sent("send") == [["hc", "send", "--json", "t9", "--force", "y"]] and not hc.sent("read")
    assert "read t9's screen" in caplog.text


def test_wait_flows(fake, tmp_path):
    """wait: idle now = 0 at once; working then idle = 0; blocked = 3; gone = 4; expect checked."""
    hc = fake([("idle", 4)])
    assert cd.wait("x") == 0 and len(hc.sent("get")) == 1
    fake([("working", 4), ("working", 4), ("idle", 4)])
    assert cd.wait("x") == 0  # the counter need not move: the dev was seen busy
    fake([("starting"), ("idle", 0)])
    assert cd.wait("x") == 0
    fake([("working", 1), ("blocked", 1)])
    assert cd.wait("x") == 3
    fake([None])
    assert cd.wait("x") == 4
    fake([("idle", 1)])
    assert cd.wait("x", expect=str(tmp_path / "nope.json")) == 1
    fake([("working", 1)])
    assert cd.wait("x", timeout=5) == 2


def test_reply_to_blocked_dev_forces_and_waits(fake):
    """A blocked dev is answered with send --force, then its turn is followed to the end."""
    hc = fake([("blocked", 3), ("working", 3), ("idle", 4)])
    assert cd.reply("x", "yes, delete build/") == 0
    (send,) = hc.sent("send")
    assert send == ["hc", "send", "--json", "t9", "--force", "yes, delete build/"]


def test_reply_to_idle_dev(fake):
    """An idle dev (a question at the end of its turn) gets a plain send and a new turn."""
    hc = fake([("idle", 3), ("working", 3), ("idle", 4)])
    assert cd.reply("x", "use option B") == 0
    assert hc.sent("send")[0] == ["hc", "send", "--json", "t9", "use option B"]


def test_reply_file_and_keys(fake, tmp_path):
    """--file sends a line pointing at the file; --keys presses keys (a dialog)."""
    ans = tmp_path / "answer.md"
    ans.write_text("Option B, keep the API.\n")
    hc = fake([("idle", 0), ("idle", 1)])
    assert cd.reply("x", file=str(ans)) == 0
    assert str(ans) in hc.sent("send")[0][-1]
    hc = fake([("blocked", 0), ("working", 0), ("idle", 1)])
    assert cd.reply("x", keys=["down", "enter"]) == 0
    assert hc.sent("keys") == [["hc", "keys", "--json", "t9", "down", "enter"]] and not hc.sent("send")


def test_reply_refusals(fake, tmp_path):
    """Working dev, gone dev, missing file, nothing to send."""
    hc = fake([("working", 0)])
    assert cd.reply("x", "hi") == 1 and not hc.sent("send")
    fake([None])
    assert cd.reply("x", "hi") == 4
    fake([("idle", 0)])
    assert cd.reply("x", file=str(tmp_path / "missing.md")) == 1
    fake([("idle", 0)])
    assert cd.reply("x", "  ") == 1


def test_reply_still_blocked_is_3(fake):
    """The answer did not unblock the dev (another question): 3 again with the screen."""
    fake([("blocked", 0), ("blocked", 0)])
    assert cd.reply("x", "y") == 3


def test_reply_cli_needs_exactly_one_input(fake):
    """The CLI refuses text together with --file or --keys."""
    fake([("idle", 0)])
    assert cd.main(["reply", "x"]) == 1
    assert cd.main(["reply", "x", "hello", "--keys", "enter"]) == 1


# ---------------------------------------------------------------- start


@pytest.fixture
def started(settings, fake, monkeypatch):
    """start() with project_root pinned and hc faked."""
    Path(settings.root).mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(cd, "project_root", lambda cwd: settings.root)
    monkeypatch.delenv("HC_TERMINAL_ID", raising=False)
    return fake


def test_start_pi_bolt_until_idle(started, tmp_path):
    """A new dev: hc run with labels and argv, then ready once idle."""
    hc = started([None, "starting", ("idle", 0)])
    assert cd.start("fix", str(tmp_path)).fresh
    (run,) = hc.sent("run")
    assert "orbit.engine=pi-bolt" in run and not any(a.startswith("orbit.lead") for a in run)
    assert _dev_argv(run, "pi-bolt")[0] == "pi-bolt"


@pytest.mark.parametrize("timeout", ["inf", "nan"])
def test_wait_refuses_unbounded_timeout(timeout):
    with pytest.raises(SystemExit) as exc:
        cd.main(["wait", "x", "--timeout", timeout])
    assert exc.value.code == 2


def test_start_reuses_live_dev(started, settings, tmp_path):
    """A live dev of that name is reused, not restarted."""
    hc = started([("idle", 0)])
    hc.launched(cd.run_args("fix", str(tmp_path), _spec("pi-bolt"), "Task", settings.root))
    assert not cd.start("fix", str(tmp_path), engine="pi-bolt").fresh
    assert not hc.sent("run")


def test_auto_routed_reuse_keeps_recorded_model(started, settings, tmp_path, monkeypatch):
    """--tier re-routing must not break reuse: the slug stays on its recorded orbit.model."""
    hc = started([("idle", 0)])
    hc.launched(cd.run_args("fix", str(tmp_path), _spec("pi-bolt", model="z/new"), "Task", settings.root))
    agent = tmp_path / "pi-agent"
    agent.mkdir(parents=True, exist_ok=True)
    (agent / "settings.json").write_text(json.dumps({"enabledModels": ["a/keep", "z/new"]}))
    (agent / "models-store.json").write_text(json.dumps({
        "a": {"models": [{"id": "keep", "cost": {"input": 1.4, "output": 4.4}}]},
        "z": {"models": [{"id": "new", "cost": {"input": 1.5, "output": 4.5}}]},
    }))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    # Auto-routing alone would pick a/keep; reuse must stay on the slug's recorded z/new.
    assert cd.resolve_spec(settings.root, tier="mid", cwd=str(tmp_path)).model == "a/keep"
    dev = cd.start("fix", str(tmp_path), tier="mid")
    assert not dev.fresh
    assert not hc.sent("run")
    with pytest.raises(RuntimeError, match="incompatible"):
        cd.start("fix", str(tmp_path), model="a/keep")


def peer(root, number, *, state="live", role="dev"):
    return {"address": f"t{number}", "state": state,
            "labels": {"orbit.project": str(root), "orbit.role": role, "orbit.number": str(number)}}


def test_number_uses_lowest_free_live_slot(started, settings):
    hc = started([None, ("idle", 0)])
    hc.peers = {"dr-first": peer(settings.root, 1), "dr-third": peer(settings.root, 3),
                "dr-foreign": peer("/other", 2), "dr-lead": peer(settings.root, 2, role="lead"),
                "dr-old": peer(settings.root, 2, state="exited"), "dr-invalid": peer(settings.root, "2.0")}
    assert cd.start("next", settings.root).number == 2
    assert "orbit.number=2" in hc.sent("run")[0]
    cd.stop("next")
    hc.states = [None, ("idle", 0)]
    assert cd.start("another", settings.root).number == 2


@pytest.mark.parametrize("old,occupied,expected", [("7", [], 7), ("7", [7], 4), (None, [], 4),
                                                  ("-1", [4], 1), ("4", [1, 4], 2)])
def test_restart_prefers_old_then_open_ticket_number(fake, settings, tmp_path, old, occupied, expected):
    hc = fake([("idle", 0), ("idle", 0)])
    hc.live = False
    hc.labels["orbit.number"] = old
    hc.peers = {f"dr-peer{n}": peer(tmp_path, n) for n in occupied}
    store = tmp_path / ".orbit/tickets.json"
    store.parent.mkdir()
    tickets = [{"id": f"T-{i}", "dev": name, "assignee": "dev", "status": status, "dev_number": n, "updated_at": "old",
                "notify_rev": 4, "notify_lead": "pause", "history": [], "extra": "keep"}
               for i, (name, status, n) in enumerate([("x", "done", 8), ("x", "canceled", 6),
                                                       ("xx", "doing", 5), ("x", "blocked", True),
                                                       ("x", "backlog", 4), ("x", "doing", 0)], 1)]
    store.write_text(json.dumps({"version": 1, "next": 7, "tickets": tickets}))
    assert cd.start("x", str(tmp_path)).number == expected
    assert hc.sent("rm")[0][-1] == "t9"
    assert json.loads(store.read_text())["tickets"] == tickets[:3] + [
        dict(t, dev_number=expected) for t in tickets[3:]]
    cd.stop("x")
    assert json.loads(store.read_text())["tickets"][-1]["dev_number"] == expected


@pytest.mark.parametrize("existing,expected", [("5", 5), (None, 2), ("1", 2)])
def test_reuse_labels_legacy_dev_and_syncs_tickets(fake, settings, tmp_path, existing, expected):
    hc = fake([("idle", 0)])
    hc.labels["orbit.number"] = existing
    hc.peers["dr-peer"] = peer(tmp_path, 1)
    store = tmp_path / ".orbit/tickets.json"
    store.parent.mkdir()
    store.write_text(json.dumps({"version": 1, "next": 2, "tickets": [
        {"id": "T-1", "dev": "x", "assignee": "dev", "status": "review", "history": []}]}))
    dev = cd.start("x", str(tmp_path))
    assert not dev.fresh and dev.number == expected and not hc.sent("run")
    assert hc.sent("label") == ([] if existing == "5" else [["hc", "label", "t9", "orbit.number=2"]])
    assert json.loads(store.read_text())["tickets"][0]["dev_number"] == expected


@pytest.mark.parametrize("cmd", ["start", "run"])
def test_full_project_waits_for_exit(cmd, started, settings, caplog):
    settings.write(state={"projects": {settings.root: {"dev": {"max_concurrent": 2}}}})
    hc = started([None])
    hc.peers = {"dr-idle": peer(settings.root, 1), "dr-starting": peer(settings.root, 2),
                "dr-foreign": peer("/other", 3), "dr-lead": peer(settings.root, 4, role="lead")}
    hc.peers["dr-idle"]["status"] = {"state": "idle"}
    del hc.peers["dr-starting"]["labels"]["orbit.number"]
    args = [cmd, "next", "--cwd", settings.root]
    if cmd == "run":
        args += ["--file", _brief(settings.tmp)]
    assert cd.main([*args, "--dry-run"]) == 0
    assert not hc.calls
    assert cd.main(args) == 75
    assert "2/2 devs" in caplog.text and "waiting for a dev slot" in caplog.text
    assert not (hc.sent("run") or hc.sent("send") or hc.sent("label"))
    hc.peers["dr-idle"]["state"] = "exited"
    hc.states = [None, ("idle", 0)]
    assert cd.start("next", settings.root).fresh


def test_lowered_limit_allows_reuse_but_no_replacement(started, settings):
    settings.write(state={"projects": {settings.root: {"dev": {"max_concurrent": 1}}}})
    hc = started([("idle", 0)])
    hc.launched(cd.run_args("fix", settings.root, _spec("pi-bolt"), "Task", settings.root))
    hc.peers["dr-other"] = peer(settings.root, 1)
    assert not cd.start("fix", settings.root).fresh
    hc.live = False
    assert cd.main(["start", "fix", "--cwd", settings.root]) == 75
    assert not hc.sent("rm") and not hc.sent("run")


@pytest.mark.parametrize("limit", [0, -1, 1.5, True, "2", [], 2**53])
def test_invalid_cap_cannot_grant_a_slot(started, settings, limit):
    hc = started([None])
    settings.write(state={"projects": {settings.root: {"dev": {"max_concurrent": limit}}}})
    assert cd.main(["start", "x", "--cwd", settings.root]) == 1
    cd.STATE.write_text("{bad")
    assert cd.main(["start", "x", "--cwd", settings.root]) == 1
    assert not hc.sent("run")


@pytest.mark.parametrize("limit", [None, "", 1])
def test_parallel_starts_serialize_discovery_and_launch(started, settings, monkeypatch, limit, installed_runtime):
    settings.write(config={"roles": {"max_concurrent": 1}},
                   state={"projects": {settings.root: {"dev": {"max_concurrent": limit}}}})
    hc = started([None])
    start = Barrier(2)
    other_scan = Event()

    def dispatch(argv, **kwargs):
        assert 0 < kwargs["timeout"] <= 2
        result = hc(argv, **kwargs)
        if argv[1] == "ls":
            # Give an unlocked second scan time to take the same empty snapshot.
            if len(hc.sent("ls")) == 1:
                other_scan.wait(0.1)
            else:
                other_scan.set()
        if argv[1] == "run":
            hc.peers[hc.name] = {"name": hc.name, "cwd": hc.cwd, "labels": hc.labels.copy(),
                                 "state": "live", "status": {"state": "idle"}, "address": "t-" + hc.name}
        return result

    def launch(name):
        start.wait(timeout=5)
        return cd.main(["start", name, "--cwd", settings.root])

    monkeypatch.setattr(cd.subprocess, "run", dispatch)
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(launch, ["alpha", "beta"])) == [0, 75 if limit else 0]
    expected = ["ls", "run", "ls"] + ([] if limit else ["run"])
    assert [a[1] for a in hc.calls if a[1] in ("ls", "run")] == expected
    assert sorted(cd.dev_number(t["labels"]) for t in hc.peers.values()) == ([1] if limit else [1, 2])
    assert (Path(settings.root) / ".orbit-migration/journal.json").is_file()


def test_unavailable_inventory_prevents_launch(started, settings, monkeypatch):
    hc = started([None])

    def dispatch(argv, **kwargs):
        if argv[1] == "ls":
            raise subprocess.TimeoutExpired(argv, kwargs["timeout"])
        return hc(argv, **kwargs)

    monkeypatch.setattr(cd.subprocess, "run", dispatch)
    with pytest.raises(RuntimeError, match="hc ls timed out"):
        cd.start("x", settings.root)
    assert not hc.sent("run")


@pytest.mark.parametrize("labels, publish", [
    ({"orbit.marker": "orbit-lead-1"}, True),
    ({"orbit.role": "dev", "orbit.marker": "orbit-lead-1"}, False),
    ({"orbit.marker": "orbit-feed-1"}, False),
    ({}, False),
    (None, False),
])
def test_dispatch_labels_only_lead_on_launch_and_reuse(fake, settings, tmp_path, monkeypatch, labels, publish):
    _git("init", "-q", cwd=tmp_path)
    monkeypatch.setenv("HC_TERMINAL_ID", "t7")
    hc = fake([None, ("idle", 0), ("idle", 0)])
    dispatch = cd.subprocess.run
    lookups = []

    def run(argv, **kwargs):
        if argv == ["hc", "get", "t7", "--json"]:
            lookups.append(argv)
            assert 0 < kwargs["timeout"] <= 2
            return subprocess.CompletedProcess(argv, 0, json.dumps({"labels": labels}))
        result = dispatch(argv, **kwargs)
        if argv[:2] == ["hc", "label"]:
            raise subprocess.TimeoutExpired(argv, kwargs["timeout"])
        return result

    monkeypatch.setattr(cd.subprocess, "run", run)
    assert cd.start("fix", str(tmp_path), dry_run=True)
    assert not hc.calls and not lookups
    assert cd.start("fix", str(tmp_path)).fresh
    assert not cd.start("fix", str(tmp_path)).fresh
    assert len(lookups) == 2
    expected = ["hc", "label", "t7", f"orbit.project={tmp_path.resolve()}"]
    assert hc.sent("label") == ([expected, expected] if publish else [])
    assert "orbit.lead=t7" in hc.sent("run")[0]


@pytest.mark.parametrize("error", [FileNotFoundError(), subprocess.TimeoutExpired("hc", 1)])
def test_label_project_skips_unavailable_hc(tmp_path, monkeypatch, error):
    (tmp_path / ".git").mkdir()
    monkeypatch.setenv("HC_TERMINAL_ID", "t7")

    def unavailable(argv, **kwargs):
        assert argv == ["hc", "get", "t7", "--json"]
        raise error

    monkeypatch.setattr(cd.subprocess, "run", unavailable)
    cd.label_project(str(tmp_path))



def test_start_failures(started, tmp_path):
    """Blocked at start-up, exited, never ready."""
    started([None, ("blocked", 0)], screen="unknown question")
    with pytest.raises(RuntimeError, match="blocked"):
        cd.start("fix", str(tmp_path))
    started([None, None])
    with pytest.raises(RuntimeError, match="exited"):
        cd.start("fix", str(tmp_path))
    started([None, "starting"], screen="loading")
    with pytest.raises(TimeoutError):
        cd.start("fix", str(tmp_path))


# ---------------------------------------------------------------- ls


def test_ls_lines_show_engine():
    """Keep the original columns and append the number, including a fallback for older devs."""
    devs = [{"name": "dr-a", "address": "t1", "status": {"state": "working"}, "cwd": "/r/.wt/a",
             "labels": {"orbit.role": "dev", "orbit.engine": "pi-bolt", "orbit.task": "A",
                        "orbit.project": "/r", "orbit.number": "2"}},
            {"name": "dr-b", "address": "t2", "labels": {"orbit.role": "dev", "orbit.project": "/o"}}]
    assert cd.ls_lines(devs, "/r", False) == ["dr-a\tt1\tworking\tpi-bolt\tA\t/r/.wt/a\tDev #2"]
    assert cd.ls_lines(devs, "/r", True)[1] == "dr-b\tt2\tstarting\t-\t\t\t-"



@pytest.mark.parametrize("kind", ["parent", "link", "read", "empty", "write", "input", "ok"])
def test_private_atomic_log(fake, tmp_path, kind, monkeypatch):
    hc = fake([("idle", 0), ("done", 1)])
    brief = _brief(tmp_path)
    folder = tmp_path / "real"
    folder.mkdir()
    target = folder / "history"
    target.write_text("previous")
    path = target
    if kind == "link":
        path = tmp_path / "link"
        path.symlink_to(target)
    if kind == "parent":
        (tmp_path / "link").symlink_to(folder)
        path = tmp_path / "link/history"
    if kind == "read":
        hc.fail_read = True
    if kind == "empty":
        hc.screen = ""
    if kind == "input":
        path = Path(brief)
    if kind == "write":
        monkeypatch.setattr(cd.os, "replace", lambda *a, **k: (_ for _ in ()).throw(OSError()))
    # A history that cannot be read or written only warns; an unsafe --log path is refused before sending.
    assert cd.main(["ask", "x", "--file", brief, "--log", str(path)]) == (1 if kind in ("parent", "link", "input") else 0)
    assert not list(folder.glob(".orbit-log-*"))
    assert Path(brief).read_text() == "# Task\ndo it\n"
    if kind == "ok":
        assert target.read_text() == hc.screen and target.stat().st_mode & 0o777 == 0o600
    else:
        assert target.read_text() == "previous"


def test_slow_history_read_keeps_a_successful_run(fake, settings, tmp_path, monkeypatch, caplog):
    """The long history read gets its own timeout. When even that is not enough, the run still succeeds."""
    hc = fake([None, ("idle", 0), ("idle", 0), ("done", 1)])
    run, waits = cd.subprocess.run, []

    def slow(argv, **kwargs):
        if argv[:2] == ["hc", "read"] and str(cd.HISTORY_LINES) in argv:
            waits.append(kwargs["timeout"])
            raise subprocess.TimeoutExpired(argv, kwargs["timeout"])
        return run(argv, **kwargs)

    monkeypatch.setattr(cd.subprocess, "run", slow)
    history = tmp_path / "history"
    history.write_text("previous")
    args = ["run", "x", "--cwd", str(tmp_path), "--file", _brief(tmp_path), "--log", str(history)]
    assert cd.main(args) == 0
    assert waits == [cd.HISTORY_TIMEOUT_S] and waits[0] > 2
    assert "Log unchanged: hc read timed out" in caplog.text and history.read_text() == "previous"
    assert hc.sent("rm")
    # An explicit stop would lose the history it was asked to save: it fails and keeps the dev.
    hc.calls.clear()
    hc.states = [("idle", 1)]
    monkeypatch.setattr(cd, "project_root", lambda cwd: str(tmp_path))
    assert cd.main(["stop", "x", "--log", str(history)]) == 1
    assert not hc.sent("kill") and not hc.sent("rm") and history.read_text() == "previous"


def test_concurrent_creator_cannot_take_launch(fake, settings, tmp_path, monkeypatch):
    hc = fake([None, ("idle", 0), ("idle", 0), ("done", 1)])
    launched = hc.launched

    def other_launch(argv):
        launched(argv)
        hc.labels["orbit.instance"] = "different-invocation"

    monkeypatch.setattr(hc, "launched", other_launch)
    assert cd.main(["run", "x", "--cwd", str(tmp_path), "--file", _brief(tmp_path)]) == 1
    assert not hc.sent("send") and not hc.sent("kill") and not hc.sent("rm")


def test_failed_send_preserves_concurrent_report(fake, tmp_path, monkeypatch):
    hc = fake([("idle", 0)])
    hc.fail_send = ["rejected"]
    report = tmp_path / "report"
    report.write_text("before")
    run = cd.subprocess.run

    def concurrent_write(argv, **kwargs):
        if argv[1] == "send":
            report.write_text("concurrent")
        return run(argv, **kwargs)

    monkeypatch.setattr(cd.subprocess, "run", concurrent_write)
    assert cd.main(["ask", "x", "--file", _brief(tmp_path), "--expect", str(report)]) == 1
    assert report.read_text() == "concurrent"
    assert [p.read_text() for p in tmp_path.glob(".orbit-previous-*")] == ["before"]


@pytest.mark.parametrize("deliverable,code", [("report", 0), ("missing", 1), ("bad_json", 1)])
def test_investigation_run_expects_markdown_and_keeps_dev(fake, settings, tmp_path, monkeypatch, deliverable, code):
    run = tmp_path / ".orbit/runs/x"
    run.mkdir(parents=True)
    store = tmp_path / ".orbit/tickets.json"
    store.write_text(json.dumps({"version": 1, "next": 2, "tickets": [
        {"id": "T-1", "dev": "x", "assignee": "dev", "kind": "investigation", "status": "doing", "history": []}]}))
    hc = fake([None, ("idle", 0), ("idle", 0), ("done", 1)])

    def send(*args, **kwargs):
        kwargs["check"]()
        path = run / "audit.md"
        if deliverable == "report":
            path.write_text("## Findings")
        (run / "report.json").write_text("{}" if deliverable == "bad_json" else json.dumps({"report": str(path)}))

    monkeypatch.setattr(cd, "send_line", send)
    assert cd.main(["run", "x", "--cwd", str(tmp_path), "--file", _brief(tmp_path)]) == code
    assert not hc.sent("kill") and not hc.sent("rm")
    saved = json.loads(store.read_text())["tickets"][0]
    assert saved["status"] == "review"
    assert saved.get("investigation_report") == (str(run / "audit.md") if deliverable == "report" else None)


@pytest.mark.parametrize("case", ["clean", "moved", "untracked", "staged", "committed", "wrong_cwd", "gone"])
def test_implementation_ask_reuses_only_clean_original_base(fake, tmp_path, case):
    work = tmp_path / ".orbit/worktrees/x"
    _git("init", "-q", "-b", "main", cwd=tmp_path)
    commit = ["-c", "user.email=a@b", "-c", "user.name=a", "commit", "-qm", "base", "--allow-empty"]
    _git(*commit, cwd=tmp_path)
    _git("worktree", "add", "-q", "-b", "orbit/x", str(work), cwd=tmp_path)
    oid = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tmp_path, text=True).strip()
    if case in ("moved", "committed"):
        _git(*commit, cwd=tmp_path if case == "moved" else work)
    if case in ("untracked", "staged"):
        (work / "experiment").write_text("keep this")
        if case == "staged":
            _git("add", "experiment", cwd=work)
    hc = fake([None] if case == "gone" else [("idle", 1), ("done", 2)])
    if case != "wrong_cwd":
        hc.cwd = str(work)
    code = cd.main(["ask", "x", "--file", _brief(tmp_path), "--if-clean", oid])
    assert code == (0 if case == "clean" else 4 if case == "gone" else 1)
    assert bool(hc.sent("send")) == (case == "clean")
    if case in ("untracked", "staged"):
        assert (work / "experiment").read_text() == "keep this"


def test_short_dev_turn_is_recorded_before_cleanup(fake, tmp_path, monkeypatch):
    hc = fake([("idle", 0), ("working", 0), ("done", 1)])
    hc.labels["orbit.instance"] = "new-launch"
    monkeypatch.setenv("HC_TERMINAL_ID", "fake-lead")
    assert cd.ask("x", _brief(tmp_path)) == 0
    queue = next((tmp_path / "private/events").glob("*.json"))
    event, = json.loads(queue.read_text())["events"]
    assert (event["kind"], event["instance"]) == ("dev-ended", "new-launch")


# ---------------------------------------------------------------- private dev inbox


@pytest.mark.parametrize("slug", ["one", "dr-one"])
def test_inbox_worktree_lifecycle(tmp_path, monkeypatch, capsys, slug):
    root, work = tmp_path / "main", tmp_path / "work"
    _git("init", "-q", "-b", "main", str(root), cwd=tmp_path)
    _git("-c", "user.email=a@b", "-c", "user.name=a", "commit", "-q", "--allow-empty", "-m", "x", cwd=root)
    _git("worktree", "add", "-q", str(work), "-b", f"orbit/{slug}", cwd=root)
    monkeypatch.setattr(cd, "SETTINGS_DIR", tmp_path / "data")
    monkeypatch.chdir(root)

    def cli(*args):
        assert cd.main([*args, "--json"]) == 0
        return json.loads(capsys.readouterr().out)

    message = tmp_path / "file"
    message.write_text("  first line\nmore!\n")
    assert cli("note", slug, "--file", str(message))["text"] == "first line\nmore!"
    assert cli("note", slug, "second")["id"] == 2
    assert cli("note", slug, "--cancel", "2")["state"] == "cancelled"
    assert cd.main(["inbox", "--mine"]) == 1
    assert cd.main(["note", "../one", "wrong"]) == 1
    assert cd.main(["note", slug, " "]) == 1
    assert cd.main(["note", slug, "x" * 4001]) == 1
    assert cd.main(["inbox", slug, "--done", "1"]) == 1
    assert cli("inbox", "two") == []
    assert cli("inbox", slug)[0]["state"] == "pending"
    (work / "src").mkdir()
    monkeypatch.chdir(work / "src")
    assert [n["state"] for n in cli("inbox", "--mine")] == ["read", "cancelled"]
    assert cli("note", slug, "third")["id"] == 3
    assert cli("inbox", "--mine", "--done", "1")["state"] == "done"
    assert cd.main(["inbox", "--mine", "--done", "2"]) == 1
    assert cd.main(["note", slug, "--cancel", "1"]) == 1
    assert [n["state"] for n in cli("inbox", slug)] == ["done", "cancelled", "pending"]
    assert cd.main(["inbox", "--mine"]) == 0
    assert capsys.readouterr().out == "#3 [read] third\n"
    assert cli("note", slug, "--cancel", "3")["state"] == "cancelled"
    assert cd.main(["inbox", "--mine", "--done", "3"]) == 1
    monkeypatch.chdir(tmp_path)
    assert cli("inbox", slug) == []


def test_inbox_concurrent_writers_and_corruption(tmp_path):
    root, data = tmp_path / "project", tmp_path / "private"
    root.mkdir()

    def add(i):
        return json.loads(subprocess.check_output([sys.executable, _PATH, "note", "--data", data,
                                                   "--json", "one", "--", f"--{i}"], cwd=root))

    with ThreadPoolExecutor(max_workers=5) as pool:
        results = list(pool.map(add, range(10)))
    assert sorted(n["id"] for n in results) == list(range(1, 11))
    path = next(data.glob("inboxes/*/one.json"))
    assert path.stat().st_mode & 0o777 == 0o600
    assert sorted(json.loads(path.read_text())["notes"], key=lambda n: n["text"]) == results
    assert not list(root.iterdir())
    broken = json.loads(path.read_text())
    broken["notes"][0]["id"] = 2
    path.write_text(json.dumps(broken))
    with pytest.raises(subprocess.CalledProcessError):
        add(11)
    assert json.loads(path.read_text()) == broken
    other = path.rename(tmp_path / "other")
    path.symlink_to(other)
    with pytest.raises(subprocess.CalledProcessError):
        add(12)
    assert path.is_symlink() and json.loads(other.read_text()) == broken


@pytest.fixture
def inbox_dev(fake, tmp_path, monkeypatch):
    hc = fake([("idle", 3)])
    hc.labels["orbit.instance"] = "launch"
    info = hc.info
    monkeypatch.setattr(hc, "info", lambda: dict(info(), created_ms=100, foreground={"pid": 42}))
    box = cd.Inbox(cd.SETTINGS_DIR, str(tmp_path), "x")
    target = dict(instance="launch", address=hc.address, created_ms=100, turn=3, pid=42)
    assert cd.main(["note", "x", "sensitive\n/command"]) == 0
    assert not hc.calls
    return box, target, hc


def test_inbox_reminder_once_without_ack_or_pasting(inbox_dev):
    box, target, hc = inbox_dev
    assert cd.main(["note", "x", "another"]) == 0
    assert cd.main(["note", "x", "withdrawn"]) == 0
    assert cd.main(["note", "x", "--cancel", "3"]) == 0
    with ThreadPoolExecutor(max_workers=3) as pool:
        assert sum(pool.map(box.deliver, [target] * 3)) == 1
    send, = hc.sent("send")
    assert send[:4] == ["hc", "send", "--json", "t9"]
    assert send[4:6] == ["--if", "idle"]
    assert len(send) == 7 and send[6].startswith("Orbit: run orbit-dev inbox --mine")
    assert not any(word in send[6] for word in ("sensitive", "another", "withdrawn", "\n"))
    with box.edit() as data:
        assert [n["state"] for n in data["notes"]] == ["pending", "pending", "cancelled"]
        assert [n.get("reminded") for n in data["notes"]] == [True, True, None]
    assert cd.main(["note", "x", "late"]) == 0
    assert not box.deliver(target)
    target["turn"] = 4
    hc.current = ("idle", 4)
    assert box.deliver(target)
    assert not box.deliver(dict(target, turn=5))
    assert len(hc.sent("send")) == 2


@pytest.mark.parametrize("change", ["working", "blocked", "starting", "error", "done", "turn", "pid", "created_ms",
                                     "instance", "address", "project", "remote", "shell", "read", "cancelled"])
def test_inbox_rechecks_identity_and_state(inbox_dev, change, monkeypatch):
    box, target, hc = inbox_dev
    if change in ("turn", "pid", "created_ms"):
        target[change] += 1
    elif change in ("instance", "address"):
        target[change] = "other"
    elif change == "project":
        hc.labels["orbit.project"] = "/foreign"
    elif change in ("remote", "shell"):
        info = hc.info
        extra = {"machine": "remote"} if change == "remote" else {"program": {"shell": True}}
        monkeypatch.setattr(hc, "info", lambda: dict(info(), **extra))
    elif change == "cancelled":
        assert cd.main(["note", "x", "--cancel", "1"]) == 0
    elif change == "read":
        assert cd.main(["inbox", "x", "--read", "1"]) == 0
    else:
        hc.states = [(change, 3)]
    if change in ("instance", "address", "project"):
        with pytest.raises(RuntimeError, match="identity mismatch"):
            box.deliver(target)
    else:
        assert not box.deliver(target)
    assert not hc.sent("send")
    with box.edit() as data:
        assert not data["notes"][0].get("reminded")


def test_inbox_paused_waiting_or_older_launch(inbox_dev, tmp_path):
    box, target, hc = inbox_dev
    folder = tmp_path / ".orbit"
    folder.mkdir()
    item = dict(id="T-1", dev="x", assignee="dev", status="doing")
    for patch in (dict(paused_at="today"), dict(depends_on=["T-2"]), dict(status="blocked"),
                  dict(status="done"), dict(status="backlog"), dict(assignee="lead")):
        (folder / "tickets.json").write_text(json.dumps(dict(version=1, next=2, tickets=[dict(item, **patch)])))
        assert not box.deliver(target)
    (folder / "tickets.json").unlink()
    with box.edit() as data:
        data["notes"][0]["at"] = 99
    assert not box.deliver(target)
    assert not hc.sent("send")


def test_inbox_timeout_never_replays_and_failure_is_bounded(inbox_dev):
    box, target, hc = inbox_dev
    hc.slow_send = [True]
    with pytest.raises(cd.HcTimeout):
        box.deliver(target)
    assert not box.deliver(dict(target, turn=4))
    assert cd.main(["note", "x", "next"]) == 0
    hc.current = ("idle", 4)
    target["turn"] = 4
    hc.fail_send = ["status_mismatch"] + ["rejected"] * 4
    for _ in range(4):
        assert not box.deliver(target)
    assert not box.deliver(target)
    assert len(hc.sent("send")) == 5


def test_inbox_cancel_and_append_during_failed_send(inbox_dev, monkeypatch):
    box, target, hc = inbox_dev
    send = cd.hc_call

    def fail(*args, **kwargs):
        if args[0] != "send":
            return send(*args, **kwargs)
        assert cd.main(["note", "x", "--cancel", "1"]) == 0
        assert cd.main(["note", "x", "later"]) == 0
        return subprocess.CompletedProcess(args, 9, "", "rejected")

    monkeypatch.setattr(cd, "hc_call", fail)
    assert not box.deliver(target)
    monkeypatch.setattr(cd, "hc_call", send)
    assert box.deliver(target)
    with box.edit() as data:
        assert [n["state"] for n in data["notes"]] == ["cancelled", "pending"]
        assert data["notes"][1]["reminded"]


def test_inbox_keeps_one_shot_dev_open(fake, settings, tmp_path):
    hc = fake([None, ("idle", 0), ("idle", 0), ("done", 1)])
    assert cd.main(["note", "x", "Still to do"]) == 0
    assert cd.main(["run", "x", "--cwd", str(tmp_path), "--file", _brief(tmp_path)]) == 0
    assert not hc.sent("kill") and not hc.sent("rm")


def test_inbox_dev_feed_can_find_tools_and_custom_home(settings, monkeypatch, tmp_path):
    home = str(tmp_path / "another app")
    monkeypatch.setenv("HERDR_APP_HOME", home)
    args = cd.run_args("x", str(tmp_path), _spec("pi-bolt"), "Task", str(tmp_path))
    launch = args[args.index("--") + 1:]
    assert launch[:2] == ["env", "HERDR_APP_HOME=" + home]
    probe = "import os,shutil; print(os.environ['HERDR_APP_HOME']); print(shutil.which('orbit-dev'))"
    output = subprocess.check_output([*launch[:6], sys.executable, "-c", probe], text=True)
    assert output.splitlines() == [home, str(_PATH.resolve())]


def test_away_admission_requires_current_selected_dev_and_both_limits(started, settings, monkeypatch):
    hc = started([None])
    root = settings.root
    cd.ticket(root, "add", "Fix", "--assignee", "dev", "--dev", "fix")
    cd.ticket(root, "add", "Other", "--assignee", "dev", "--dev", "other")
    away = ["away", "start", "--root", root, "--tickets", "T-1", "--max-concurrent", "1",
            "--until", "4102444800"]
    assert cd.main(away) == 0
    args = ["start", "fix", "--cwd", root]
    assert cd.main(args) == 1
    assert cd.main([*args, "--mandate", "M-2"]) == 1
    assert cd.main(["start", "other", "--cwd", root, "--mandate", "M-1"]) == 1
    args += ["--mandate", "M-1"]
    hc.peers = {"dr-busy": peer(root, 1)}
    assert cd.main(args) == 75
    hc.peers = {}
    cd.ticket(root, "set", "T-1", "--paused", "yes")
    assert cd.main(args) == 1
    cd.ticket(root, "set", "T-1", "--paused", "no", "--depends-on", "T-2")
    assert cd.main(args) == 1
    cd.ticket(root, "set", "T-1", "--depends-on", "none", "--title", "Changed scope")
    assert cd.main(args) == 1
    assert not hc.sent("run")
    cd.ticket(root, "set", "T-1", "--title", "Fix", "--status", "doing")
    hc.states = [None, ("idle", 0)]
    assert cd.main(args) == 0
    assert cd.main(["away", "stop", "M-1", "--root", root, "--revision", "1"]) == 0
    assert cd.main(["ask", "fix", "--file", _brief(settings.tmp), "--mandate", "M-1"]) == 1
    assert cd.main(["reply", "fix", "continue"]) == 1
    assert not hc.sent("send")
    assert cd.main(["away", "resume", "M-1", "--root", root]) == 0
    assert cd.main(args) == 1
    assert cd.main(args[:-2]) == 0
    assert cd.main(away) == 1  # still doing
    cd.ticket(root, "set", "T-1", "--status", "todo")
    assert cd.main(away) == 0
    monkeypatch.setattr(cd.time, "time", lambda: 4102444800)
    assert cd.main([*args[:-1], "M-2"]) == 1
    assert cd.main(args[:-2]) == 1


def test_away_checks_inbox_delivery_only(inbox_dev, tmp_path_factory, monkeypatch):
    box, target, hc = inbox_dev
    monkeypatch.setattr(cd, "SETTINGS_DIR", tmp_path_factory.mktemp("herdr"))
    root = box.root
    cd.ticket(root, "add", "Fix", "--assignee", "dev", "--dev", "x")
    assert cd.main(["away", "start", "--tickets", "T-1", "--max-concurrent", "1", "--until", "4102444800"]) == 0
    cd.ticket(root, "set", "T-1", "--status", "doing")
    assert cd.main(["note", "x", "Check existing tests"]) == 0
    assert cd.main(["inbox", "x"]) == 0
    deliver = ["inbox", "x", "--deliver", json.dumps(target)]
    assert cd.main(deliver) == 1
    assert cd.main([*deliver, "--mandate", "M-2"]) == 1
    assert not hc.sent("send")
    assert cd.main([*deliver, "--mandate", "M-1"]) == 0
    assert len(hc.sent("send")) == 1
    assert cd.main(["away", "stop", "M-1", "--revision", "1"]) == 0
    assert cd.main(["note", "x", "Save for later"]) == 0
    assert cd.main(deliver) == 1
    assert len(hc.sent("send")) == 1


def test_new_catalog_values_pass_through_dry_run(settings, monkeypatch, capsys):
    settings.write(state={"projects": {settings.root: {"dev": {"engine": "pi-bolt"}}}})
    monkeypatch.setattr(cd, "project_root", lambda cwd: settings.root)
    assert cd.main(["start", "probe", "--cwd", str(settings.tmp), "--engine", "pi-bolt", "--dry-run",
                    "--model", "provider/next-model", "--effort", "xhigh"]) == 0
    args = _dev_argv(shlex.split(capsys.readouterr().out), "pi-bolt")
    assert "provider/next-model" in args
    assert args[args.index("--thinking") + 1] == "xhigh"


