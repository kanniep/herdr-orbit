#!/usr/bin/env python3
"""Preparation release. Keep a runnable copy outside the checkout and either mod tree."""
import argparse
import fcntl
import os
from pathlib import Path
import re
import runpy
import shlex
import stat
import subprocess
import sys
import tempfile

from home import _rename, journal
import legacy
import recovery

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent
STAGED = HERE.name.startswith("retry-") and SOURCE.name == ".orbit-migration"
UPDATER = HERE / "updater" if STAGED else SOURCE / "mods/orbit/bin/orbit-update"
journal.owned(UPDATER)
api = runpy.run_path(str(UPDATER))


def private(path):
    if not os.path.lexists(path):
        path.mkdir(mode=0o700)
        journal.sync_directory(path.parent)
    if stat.S_IMODE(journal.owned(path, directory=True).st_mode) != 0o700:
        raise ValueError(f"Unsafe recovery directory: {path}")


def freeze_helper(home, source, target):
    """Can also run under *only* a legacy lock. No writes in either installation."""
    data = home / "data"
    root = data / ".orbit-migration"
    journal.owned(data, directory=True)
    private(root)
    request = dict(version=1, home=str(home), identity=journal.identity(home),
                   source=str(source), target=target)
    files = {name: HERE / name for name in (
        "upgrade.py", "recovery.py", "legacy.py", "home/__init__.py", "home/journal.py",
        "home/drain.py", "home/herdr.py")}
    for filename in ("switch.py", "runtime.py", "project/__init__.py", "project/git.py", "project/records.py"):
        files[filename] = HERE / filename
    files["updater"] = UPDATER
    build = Path(tempfile.mkdtemp(dir=root, prefix=".stage-"))
    (build / "home").mkdir(mode=0o700)
    (build / "project").mkdir(mode=0o700)
    for name, path in files.items():
        journal.owned(path)
        journal.atomic_write(build / name, path.read_bytes(), 0o400, lambda: None)
    journal.atomic_write(build / "request.json", journal.encode(request), 0o600, lambda: None)
    retry = build.with_name("retry-" + build.name[7:])
    _rename(build, retry)
    return retry / "upgrade.py"


def stage(home, target):
    retry = freeze_helper(home, SOURCE, target)
    command = shlex.join(["python3", "-B", str(retry)])
    raise ValueError(f"Maintenance required. Let the updater exit and finish all sessions. "
                     f"Run {command} --plan then {command} --resume. "
                     "An older pull may already have disconnected linked tools.")


def installer(action, raw_home, flags, *, guard):
    home = Path(raw_home).absolute()
    data_parent = home / "data"
    present = [name for name in legacy.LEGACY if os.path.lexists(data_parent / name)]
    if len(present) > 1 or (present and os.path.lexists(data_parent / "orbit")):
        raise ValueError(f"Both installation directories exist in {data_parent}")
    family = present[0] if present else "orbit"
    data = data_parent / family
    if SOURCE in data.resolve().parents:
        raise ValueError(f"{data} overlaps this checkout")
    for name in (*legacy.LEGACY, "orbit"):
        path = data_parent / name
        if path.parent.is_symlink() or path.is_symlink() or (path / "install.json").is_symlink():
            raise ValueError(f"Unsafe installation path: {path}")
    state = data_parent / ".orbit-migration"
    active = os.path.lexists(state / "active")
    old_state = data_parent / ".director-migration"
    old_active = os.path.lexists(old_state / "active")
    if action == "rollback" and not guard:
        # A later copy update has its own payload-only rollback.
        if (active or (os.path.lexists(state / "current") and not api["read_json"](data / "install.json").get("rollback"))):
            os.execv(sys.executable, [sys.executable, "-B", str(HERE / "upgrade.py"), "--rollback", "--home", str(home)])
        if old_active:
            record = api["read_json"](old_state / "active")
            retry = Path(record["retry"])
            if not retry.is_file():
                raise ValueError(f"Missing recovery helper: {retry}")
            os.execv(sys.executable, [sys.executable, "-B", str(retry), "--rollback"])
    if active or old_active:
        raise ValueError("Upgrade in progress. Run ./install.sh --migrate --session NAME or --rollback.")
    if family in legacy.LEGACY or any(os.path.lexists(home / "mods" / name) for name in legacy.LEGACY):
        if os.path.lexists(data_parent / "orbit"):
            raise ValueError(f"Both installation directories exist in {data_parent}")
        if os.getenv("_ORBIT_LOCK_FD"):
            if not os.path.samestat(os.fstat(int(os.environ["_ORBIT_LOCK_FD"])), (data / "install.lock").lstat()):
                raise ValueError("Wrong installation lock")
        stage(home, None)
    gate, lock = api["installation_locks"](data, inherit=True)
    if guard:
        return
    for fd, key in ((gate, "_ORBIT_GATE_FD"), (lock, "_ORBIT_LOCK_FD")):
        os.set_inheritable(fd, True)
        os.environ[key] = str(fd)
    os.execvp("bash", ["bash", str(SOURCE / "install.sh"), *flags])


def read_generation(marker):
    name = recovery.read_record(marker)["generation"]
    if not re.fullmatch(r"generation-[a-f0-9]{32}", name):
        raise ValueError("Invalid generation name")
    return name


def main():
    for old_key, new_key in (("_DIRECTOR_GATE_FD", "_ORBIT_GATE_FD"),
                             ("_DIRECTOR_LOCK_FD", "_ORBIT_LOCK_FD")):
        if old_key in os.environ and new_key not in os.environ:
            os.environ[new_key] = os.environ[old_key]
    if sys.argv[1:2] in (["--installer"], ["--guard"]):
        installer(sys.argv[2], sys.argv[3], sys.argv[4:], guard=sys.argv[1] == "--guard")
        return
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    parser.add_argument("--session", help="explicit local HC_SESSION for this Herdr home")
    parser.add_argument("--source", help="require this installation clone")
    parser.add_argument("--target", help="full reviewed upstream Git commit, before pulling")
    for mode in ("plan", "resume", "rollback", "activate"):
        modes.add_argument("--" + mode, action="store_true")
    modes.add_argument("--stage", help=argparse.SUPPRESS)
    parser.add_argument("--home", type=Path)
    args = parser.parse_args()
    request = {}
    if STAGED:
        request = recovery.read_record(HERE / "request.json")
    home = (args.home or Path(request.get("home") or os.getenv("HERDR_APP_HOME") or
                              Path.home() / ".config/herdr-app")).absolute()
    if request and (str(home) != request["home"] or not journal.same_identity(request["identity"], journal.identity(home))):
        raise ValueError("Recovery helper belongs to another home")
    if args.target:
        if STAGED or not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", args.target):
            raise ValueError("Expected the full reviewed upstream commit in the source helper")
        request["target"] = args.target
    if args.source:
        if STAGED:
            raise ValueError("Recovery source is already pinned")
        request["source"] = args.source
    if args.session:
        os.environ["HC_SESSION"] = args.session
    os.environ["HERDR_APP_HOME"] = str(home)
    for key in list(os.environ):
        if key.startswith("GIT_") and key not in ("GIT_CONFIG_NOSYSTEM", "GIT_CONFIG_GLOBAL", "GIT_ALLOW_PROTOCOL"):
            os.environ.pop(key)
    try:
        data, family = legacy.installation(home / "data", default="claudex")
    except ValueError as error:
        raise ValueError(str(error)) from None
    source_hint = None
    manifest = data / "install.json"
    if manifest.is_file():
        try:
            source_hint = api["read_json"](manifest).get("source")
        except (OSError, ValueError, KeyError, TypeError):
            pass
    root = recovery.state_root(data.parent, source_hint)
    marker = root / "active"
    old_markers = [data.parent / ("." + name + "-migration") / "active" for name in legacy.LEGACY]
    old_markers = [path for path in old_markers if os.path.lexists(path)]
    if len(old_markers) > 1:
        raise ValueError("Both legacy migration records exist")
    old_marker = old_markers[0] if old_markers else None
    if args.activate or (marker.exists() and (args.rollback or args.resume)
                         and (root / read_generation(marker) / "switch.json").exists()):
        if args.activate and not marker.exists() and old_marker is not None:
            if not args.session:
                raise ValueError("Specify --session NAME for the closed window's local core")
            import runtime
            def idle(data, *, no_sessions):
                runtime.drain(home, args.session)
            api["require_idle"] = idle
            gate, lock = api["installation_locks"](data, maintenance=True)
            try:
                def retry(source, target):
                    return HERE / "upgrade.py" if STAGED else freeze_helper(home, source, target)
                recovery.prepare(home, api, request, retry, plan=False, rollback=False, root=root)
            finally:
                os.close(lock)
                os.close(gate)
        from switch import cutover
        cutover(home, api, args.session, rollback=args.rollback)
        if old_marker is not None and os.path.lexists(old_marker):
            journal.owned(old_marker)
            old_marker.unlink()
            journal.sync_directory(old_marker.parent)
        return
    if args.rollback and not marker.exists() and (root / "current").exists():
        from switch import cutover
        cutover(home, api, args.session, rollback=True)
        return
    journal.owned(data, directory=True)
    if not (data / "install.json").is_file() or "files" not in api["read_json"](data / "install.json"):
        raise ValueError("Missing ownership manifest. Run the prior verified installer first.")
    if family in legacy.LEGACY and os.path.lexists(data.parent / "orbit"):
        raise ValueError("Both installation directories exist")
    if not args.plan:
        api["installation_locks"](data, inherit=True, maintenance=True)
        fd = os.open(data, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        fcntl.flock(fd, fcntl.LOCK_EX)
        if not os.path.samestat(os.fstat(fd), journal.owned(data, directory=True)):
            raise ValueError("Installation changed while waiting for locks")
        private(root)
    if args.stage:
        stage(home, args.stage)

    def retry(source, target):
        return HERE / "upgrade.py" if STAGED else freeze_helper(home, source, target)

    if args.session:
        import runtime
        def idle(data, *, no_sessions):
            runtime.drain(home, args.session)
        api["require_idle"] = idle
        if args.plan:
            runtime.preflight(home, args.session)
    recovery.prepare(home, api, request, retry, plan=args.plan, rollback=args.rollback, root=root)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, TypeError, KeyError, AttributeError, subprocess.SubprocessError) as error:
        sys.exit(f"Orbit: {error}")
