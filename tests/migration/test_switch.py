"""Cross the namespace boundary against a real prior installer and a disposable core."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from test_upgrade import failed, helper, preparation, publish


def prepare(lab, mode, skip=True, revision=None):
    if skip:
        lab.install(mode)
    else:
        preparation(lab, mode)
    target = publish(lab, rename=True, revision=revision)
    # A durable queue survives the migration. Only active claims block the swap.
    queue = lab.data / "ticket-queue.json"
    pending = queue.read_bytes()
    queue.write_text('{"events":[]}')
    assert "Maintenance required" in failed(lab, lab.tools / ("claudex-update" if skip else "director-update"), "apply")
    queue.write_bytes(pending)
    lab.run(sys.executable, "-B", helper(lab), "--resume")
    return target


def switch(lab):
    return lab.run("./install.sh", "--migrate", "--session", lab.env["HC_SESSION"], cwd=lab.source)


def assert_issues_installed(lab, mode):
    assert not (lab.skills / "orbit/SKILL.md").exists()
    assert not (lab.skills / "orbit/LEAD.md").exists()
    assert not os.path.lexists(lab.account / "skills/orbit")
    assert not (lab.skills / "orbit-issues/SKILL.md").exists()
    assert not (lab.skills / "orbit-issues/LEAD.md").exists()
    assert not os.path.lexists(lab.account / "skills/orbit-issues")
    assert (lab.tools / "orbit-github").is_file()


@pytest.mark.parametrize("mode", ["copy", "link"])
@pytest.mark.parametrize("skip", [True, False])
def test_install_cutover(lab, mode, skip):
    target = prepare(lab, mode, skip)
    data = lab.app / "data/orbit"
    expected = lab.data.stat().st_ino
    lock = (lab.data / "install.lock").stat().st_ino
    queue = (lab.data / "ticket-queue.json").read_bytes()
    assert "Orbit installed" in switch(lab)
    assert "already complete" in switch(lab)
    assert data.stat().st_ino == expected and not lab.data.exists()
    assert (data / "install.lock").stat().st_ino == lock
    assert (data / "ticket-queue.json").read_bytes() == queue
    assert not (lab.app / "mods/claudex").exists()
    assert not list(lab.tools.glob("claudex-*"))
    assert (lab.tools / "orbit-ticket").is_symlink() == (mode == "link")
    assert (lab.source / ".git/orbit-install").read_bytes().startswith(b"orbit-hooks-3\0")
    assert not (lab.source / ".git/claudex-install").exists()
    assert not (lab.skills / "orbit/SKILL.md").exists()
    assert not (lab.skills / "orbit/LEAD.md").exists()
    assert not os.path.lexists(lab.account / "skills/orbit")
    assert_issues_installed(lab, mode)
    assert not os.path.lexists(lab.account / "skills/claudex")
    assert json.loads((data / "install.json").read_bytes())["commit"] == target
    assert json.loads((lab.core / "core.json").read_bytes())["version"] == 18
    assert len(list((data / "drafts").iterdir())) == 2
    assert all("/.orbit/" in json.loads(p.read_bytes())["file"] for p in (data / "drafts").iterdir())
    assert lab.meta.exists()
    lab.run("./install.sh", "--rollback", cwd=lab.source)
    assert lab.data.stat().st_ino == expected and not data.exists()
    assert (lab.tools / "claudex-ticket").is_file()
    assert not os.path.lexists(lab.skills / "orbit-issues")
    assert not os.path.lexists(lab.account / "skills/orbit-issues")
    assert (lab.data / "ticket-queue.json").read_bytes() == queue
    assert json.loads((lab.core / "core.json").read_bytes())["value"] == lab.fixture("core")["value"]


def test_first_open_defers_only_busy_project_and_restores_dirty_worktrees(lab):
    prepare(lab, "copy")
    switch(lab)
    before = lab.git_inventory(lab.work)
    old = lab.inventory(lab.meta)
    other = lab.base / "other"
    (other / ".claudex").mkdir(parents=True)
    (other / ".claudex/memory.md").write_text("unchanged")
    terminal = lab.core / "terminals.json"
    terminal.write_text(json.dumps([dict(address="t8", state="live", cwd=str(lab.work),
        labels={"claudex.project": str(lab.root), "claudex.role": "dev"}, status={"state": "working"})]))
    ticket = lab.tools / "orbit-ticket"
    assert "deferred" in failed(lab, ticket, "list", "--root", lab.root)
    assert lab.inventory(lab.meta) == old and not (lab.root / ".orbit").exists()
    assert lab.run(ticket, "list", "--json", cwd=other).strip() == "[]"
    assert (other / ".orbit/memory.md").read_text() == "unchanged"
    new_root = lab.base / "new project"
    new_root.mkdir()
    lab.git("init", "-q", "-b", "main", cwd=new_root)
    lab.git("commit", "--allow-empty", "-qm", "base", cwd=new_root)
    lab.git("branch", "orbit/existing", cwd=new_root)
    lab.run(ticket, "add", "New project work", cwd=new_root)
    lab.git("branch", "orbit/later", cwd=new_root)
    terminal.write_text("[]")
    lab.git("branch", "orbit/trace")
    assert "collision" in failed(lab, ticket, "list", "--root", lab.root)
    assert lab.inventory(lab.meta) == old and not (lab.root / ".orbit").exists()
    lab.git("branch", "-d", "orbit/trace")
    runtime = lab.app / "data/orbit/migration/runtime.py"
    for _ in range(2):
        check = lab.run(sys.executable, "-B", runtime, lab.app, lab.root)
        assert json.loads(check) == {"root": str(lab.root), "git": True}
    work = lab.root / ".orbit/worktrees/trace"
    assert lab.git_inventory(work)["status"] == before["status"]
    assert lab.git_inventory(work)["branch"] == "orbit/trace"
    assert len(json.loads(lab.run(ticket, "list", "--all", "--json", cwd=work))) > 0
    notes = json.loads(lab.run(lab.tools / "orbit-dev", "inbox", "trace", "--json", cwd=work))
    assert notes[0]["text"] == "Check staged edits"
    (work / "new").write_text("newer edit")
    lab.run(ticket, "add", "Work after upgrade", cwd=work)
    other.rename(lab.base / "unavailable")
    assert str(other) in failed(lab, "./install.sh", "--rollback")
    assert not lab.meta.exists()
    assert not (lab.app / "data/.orbit-migration/active").exists()
    (lab.base / "unavailable").rename(other)
    crash = """
import os, sys
sys.path.insert(0, sys.argv[1])
import home, switch, upgrade
rename = home._rename
def archive(src, dst):
    rename(src, dst)
    if dst.name.startswith('.orbit-undo-'):
        os._exit(73)
home._rename = archive
switch.cutover(upgrade.Path(os.environ['HERDR_APP_HOME']), upgrade.api, None, rollback=True)
"""
    proc = subprocess.run([sys.executable, "-B", "-c", crash, lab.source / "migration"],
                          env=lab.env, cwd=lab.root, capture_output=True, timeout=30)
    assert proc.returncode == 73, proc.stderr
    lab.run("./install.sh", "--rollback", cwd=lab.source)
    assert lab.git_inventory(lab.work) == before
    now = lab.inventory(lab.meta)
    assert {k for k in set(old) | set(now) if old.get(k) != now.get(k)} == {"tickets.json", "worktrees/trace/new"}
    assert (lab.work / "new").read_text() == "newer edit"
    assert json.loads((lab.meta / "tickets.json").read_bytes())["tickets"][-1]["title"] == "Work after upgrade"
    assert (other / ".claudex/memory.md").read_text() == "unchanged"
    assert json.loads((new_root / ".claudex/tickets.json").read_bytes())["tickets"][0]["title"] == "New project work"
    assert lab.git("branch", "--format=%(refname:short)", cwd=new_root).splitlines() == [
        "claudex/later", "main", "orbit/existing"]


@pytest.mark.parametrize("mode", ["copy", "link"])
def test_update_from_migrated_release_and_reinstall(lab, mode):
    # Migrate claudex -> Director with the published v0.1.68 installer, then Director -> Orbit.
    previous = prepare(lab, mode, revision="20e9b1e02631c72e7446d2366fd3256b404cb0e8")
    switch(lab)
    director = lab.app / "data/director"
    (director / "ticket-queue.json").write_text('{"events":[]}')
    target = publish(lab, rename=True)
    assert "different installation schema" in failed(lab, lab.tools / "director-update", "apply")
    lab.git("pull", "--ff-only", cwd=lab.source)
    flags = ["--link"] if mode == "link" else []
    message = failed(lab, "./install.sh", *flags)
    assert "Maintenance required" in message and "--resume" in message
    lab.run(sys.executable, "-B", helper(lab), "--resume")
    assert "Orbit installed" in switch(lab)
    data = lab.app / "data/orbit"
    assert json.loads((data / "install.json").read_bytes())["commit"] == target
    assert_issues_installed(lab, mode)
    if mode == "copy":
        lab.run("./install.sh", "--rollback", cwd=lab.source)
        assert json.loads((director / "install.json").read_bytes())["commit"] == previous
        assert not os.path.lexists(lab.skills / "orbit-issues")
        assert not os.path.lexists(lab.account / "skills/orbit-issues")
        assert not (lab.tools / "orbit-github").exists()
        assert (lab.skills / "director/SKILL.md").exists()
        assert (lab.account / "skills/director").samefile(lab.skills / "director")
        message = failed(lab, "./install.sh")
        assert "Maintenance required" in message and "--resume" in message
        lab.run(sys.executable, "-B", helper(lab), "--resume")
        assert "Orbit installed" in switch(lab)
        assert_issues_installed(lab, mode)
    lab.run("./install.sh", *(["--link"] if mode == "link" else []), cwd=lab.source)
    assert_issues_installed(lab, mode)


@pytest.mark.parametrize("conflict", ["primary", "account"])
def test_cutover_preserves_foreign_issues_paths(lab, conflict):
    prepare(lab, "copy")
    tool = lab.tools / "orbit-github"
    tool.write_text("mine")
    primary = lab.skills / "orbit-issues"
    account = lab.account / "skills/orbit-issues"
    if conflict == "primary":
        primary.mkdir()
        (primary / "notes").write_text("mine")
    else:
        account.symlink_to(primary)  # Even a matching link is not ours.
    switch(lab)
    assert not os.path.lexists(account) if conflict == "primary" else account.readlink() == primary
    assert not (primary / "SKILL.md").exists()
    entries = json.loads((lab.app / "data/orbit/install.json").read_bytes())["files"]
    assert not {str(account), str(tool)} & {e["path"] for e in entries}
    lab.run("./install.sh", "--rollback", cwd=lab.source)
    assert tool.read_text() == "mine"
    if conflict == "primary":
        assert (primary / "notes").read_text() == "mine"
    else:
        assert account.readlink() == primary and not primary.exists()


def test_later_copy_rollback_only_restores_orbit_payload(lab):
    prepare(lab, "copy")
    switch(lab)
    src = lab.source / "mods/orbit/main.js"
    original = src.read_bytes()
    src.write_bytes(original + b"\n// next release\n")
    lab.run("./install.sh", cwd=lab.source)
    installed = lab.app / "mods/orbit/main.js"
    assert installed.read_bytes() == src.read_bytes()
    lab.run("./install.sh", "--rollback", cwd=lab.source)
    assert installed.read_bytes() == original
    assert not lab.data.exists()


def test_cutover_blocks_occupied_home_and_preserves_later_edits(lab):
    prepare(lab, "copy")
    sock = lab.app / "herdr-app.sock"
    sock.touch()
    cmd = ["./install.sh", "--migrate", "--session", lab.env["HC_SESSION"]]
    assert "window" in failed(lab, *cmd)
    sock.unlink()
    assert lab.data.is_dir()
    lab.env["CLAUDEX_CODEX"] = "value-never-disclosed"
    msg = failed(lab, *cmd)
    assert "CLAUDEX_CODEX" in msg and "value-never-disclosed" not in msg
    del lab.env["CLAUDEX_CODEX"]
    switch(lab)
    path = lab.app / "programs.json"
    path.write_text('{"custom": 123}')
    assert "Changed since upgrade" in failed(lab, "./install.sh", "--rollback")
    assert path.read_text() == '{"custom": 123}'
    assert (lab.app / "data/orbit").exists() and not lab.data.exists()


def test_reviewed_target_before_pull_cache_remaps_and_next_update(lab):
    lab.install("link")
    target = publish(lab, rename=True)
    lab.git("fetch", "-q", cwd=lab.source)
    # Independent helper, before the linked checkout is changed.
    cli = [sys.executable, "-B", Path(__file__).resolve().parents[2] / "migration/upgrade.py",
           "--target", target, "--session", lab.env["HC_SESSION"]]
    keys = lab.app / "keys.json"
    obj = json.loads(keys.read_bytes())
    obj["mod:claudex"] = {"f8": "claudex.save", "ctrl-a": "personal"}
    keys.write_text(json.dumps(obj))
    cache = lab.base / "cache/claudex/claude"
    cache.mkdir(parents=True)
    (cache / "t7.json").write_text("{}")
    assert json.loads(lab.run(*cli, "--plan"))["target"] == target
    lab.run(*cli, "--resume")
    assert lab.git("rev-parse", "HEAD", cwd=lab.source) == target
    assert (lab.tools / "claudex-dev").is_file()
    switch(lab)
    assert (lab.base / "cache/orbit/claude/t7.json").read_text() == "{}"
    assert not cache.parent.exists()
    assert json.loads(keys.read_bytes())["mod:orbit"] == {"f8": "orbit.save", "ctrl-a": "personal"}
    data = lab.app / "data/orbit"
    store = json.loads(next(data.glob("store-*.json")).read_bytes())
    assert json.loads(store["orbit.files.view"])[str(lab.root)]["sel"] == str(lab.root / ".orbit/worktrees/trace")
    assert "pending" in failed(lab, lab.tools / "orbit-update", "apply")
    (data / "ticket-queue.json").write_text('{"events":[]}')
    update = subprocess.run([lab.tools / "orbit-update", "apply"], cwd=lab.root, env=lab.env,
                            capture_output=True, text=True, timeout=30)
    assert update.returncode == 0, update.stderr
    assert not lab.data.exists()
    assert json.loads((data / "install.json").read_bytes())["schema"] == 3
    assert (data / "migration/runtime.py").is_file()
    assert not (lab.app / "mods/claudex").exists()


@pytest.mark.parametrize("undo", [False, True])
def test_process_death_after_data_move(lab, undo):
    prepare(lab, "copy")
    code = """
import os, sys
sys.path.insert(0, sys.argv[1])
import switch, upgrade
def die(i, state):
    if i == 0 and state == 'applied':
        os._exit(73)
switch.cutover(upgrade.Path(os.environ['HERDR_APP_HOME']), upgrade.api, os.environ['HC_SESSION'], checkpoint=die)
"""
    proc = subprocess.run([sys.executable, "-B", "-c", code, lab.source / "migration"],
                          env=lab.env, cwd=lab.root, capture_output=True, timeout=30)
    assert proc.returncode == 73, proc.stderr
    assert (lab.app / "data/orbit").exists() and not lab.data.exists()
    assert "Upgrade in progress" in failed(lab, "./install.sh")
    assert "Wrong core" in failed(lab, "./install.sh", "--migrate", "--session", "wrong")
    lab.run(sys.executable, "-B", helper(lab), "--rollback" if undo else "--resume")
    assert (lab.app / "mods/orbit").exists() != undo
    assert lab.data.exists() == undo
    assert not (lab.app / "data/.orbit-migration/active").exists()


def interrupt_every_step(path, root, scope, actions, adapter):
    """Stop once before each mutation and once after it, then load the disk journal again."""
    from migration import home

    class Interrupted(Exception):
        pass

    for reverse in (False, True):
        events = []
        prefix = "undo_" if reverse else ""

        def interrupt(i, event):
            if event in (prefix + "intent", prefix + "applied"):
                assert (i, event) not in events
                events.append((i, event))
                raise Interrupted

        def run():
            return home.run(path, scope=scope, root=root, actions=actions, reverse=reverse,
                            check=lambda: None, inspect=adapter.inspect, apply=adapter.apply, checkpoint=interrupt)

        while True:
            try:
                result = run()
                break
            except Interrupted:
                continue
        assert len(events) == len(actions) * 2
        assert result["phase"] == ("rolled_back" if reverse else "committed")
        assert run() == run() == result


def test_each_publication_and_worktree_boundary(lab, monkeypatch):
    from migration import project
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "migration"))
    import switch as coordinator
    import upgrade

    prepare(lab, "link")
    state = lab.app / "data/.orbit-migration"
    record = coordinator.runtime.read(state / "active")
    generation = state / record["generation"]
    before = lab.inventory(lab.data)
    session = lab.env["HC_SESSION"]
    plan = coordinator.Publication(lab.app, generation, record, upgrade.api, session)
    actions = plan.build()
    adapter = coordinator.Adapter(lab.app, rpc=coordinator.runtime.rpc_for(session))
    interrupt_every_step(generation / "interrupt", lab.app, "home", actions, adapter)
    assert lab.inventory(lab.data) == before
    assert (lab.tools / "claudex-dev").is_file()
    before = lab.git_inventory(lab.work)
    steps = project.plan(lab.root, stage=lab.root / ".orbit-stage-test")
    interrupt_every_step(lab.root / ".git/move-log", lab.root, "project", steps, project.Adapter(lab.root))
    assert lab.git_inventory(lab.work) == before


def test_release_copy_reupgrade_and_historical_brief(lab):
    lab.install(revision="807dd0cbe891a3aef1722dc5a7af892c101065f9")
    publish(lab, rename=True)
    lab.git("pull", "--ff-only", cwd=lab.source)
    assert "Maintenance required" in failed(lab, "./install.sh")
    cli = [sys.executable, "-B", helper(lab)]
    for attempt in range(2):
        lab.run(*cli, "--resume")
        switch(lab)
        script = lab.app / "mods/orbit/brief.py"
        lab.run(sys.executable, "-B", "-c", """
import runpy, sys
message = runpy.run_path(sys.argv[1])["message"]
for value in ("Claudex: event", "Orbit: event", "You are the Claudex lead for /demo"):
    assert not message({"type": "message", "message": {"role": "user", "content": value}})
""", script)
        if not attempt:
            lab.run("./install.sh", "--rollback", cwd=lab.source)


def test_refuse_incomplete_ownership_and_insufficient_disk(lab, monkeypatch):
    lab.install()
    manifest = lab.data / "install.json"
    old = manifest.read_bytes()
    manifest.write_text('{"mode":"copy"}')
    cli = [sys.executable, "-B", Path(__file__).resolve().parents[2] / "migration/upgrade.py"]
    assert "ownership manifest" in failed(lab, *cli, "--resume")
    assert not (lab.app / "data/orbit").exists()
    manifest.write_bytes(old)
    monkeypatch.syspath_prepend(str(cli[-1].parent))
    import recovery
    from types import SimpleNamespace
    monkeypatch.setattr(recovery.shutil, "disk_usage", lambda _: SimpleNamespace(free=0))
    with pytest.raises(ValueError, match="Insufficient recovery space"):
        recovery.freeze(lab.base / "generation", {"mod": ("100644", b"test")})
    assert not (lab.base / "generation").exists()
    assert lab.data.exists() and manifest.read_bytes() == old
