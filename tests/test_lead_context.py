import json
import os
from pathlib import Path
import subprocess

import pytest


BIN = Path(__file__).resolve().parents[1] / "mods/orbit/bin"


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, text=True, capture_output=True).stdout


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "test@example.com")
    git(root, "config", "user.name", "Test")
    (root / "README.md").write_text("x\n")
    git(root, "add", "README.md")
    git(root, "commit", "-qm", "init")
    home = tmp_path / "home"
    (home / ".config/herdr-app/data/orbit").mkdir(parents=True)
    return type("Project", (), {"root": root, "home": home, "tmp": tmp_path})


def dev(project, *args, cwd=None, check=True, **extra):
    env = {**os.environ, "HOME": str(project.home), "HERDR_APP_HOME": str(project.home / ".config/herdr-app")}
    for name in ("PI_CODING_AGENT_DIR", "PI_SAWTOOTH_MEMORY_DIR", "PI_SAWTOOTH_BASE_MEMORY_DIR", "PI_SAWTOOTH_MEMORY_DISABLE", "HC_TERMINAL_ID"):
        env.pop(name, None)
    env.update(extra)
    res = subprocess.run(["python3", str(BIN / "orbit-dev"), *args], cwd=cwd or project.root,
                         env=env, text=True, capture_output=True)
    if check and res.returncode != 0:
        raise AssertionError(res.stderr or res.stdout)
    return res


def test_empty_context_does_not_create_metadata(project):
    p = project
    data = json.loads(dev(p, "context", "--json").stdout)
    assert data["state"] is None and data["memory"] is None
    assert data["instructions"] == data["pi_memory"] == []
    assert not data["instructions_truncated"]
    assert "pi-sawtooth" in data["reminder"] and "orbit-ticket learned" in data["reminder"]
    assert not (p.root / ".orbit").exists()


def test_context_discovers_sawtooth_memory_and_instructions_from_worktree(project):
    p = project
    agent = p.home / ".pi/agent"
    root_sha8 = git(p.root, "rev-list", "--max-parents=0", "HEAD").strip()[:8]
    mem = agent / "memory/memories" / f"repo-{root_sha8}" / "20261228-090000-1234.md"
    mem.parent.mkdir(parents=True)
    mem.write_text("---\nid: 20261228-090000-1234\n---\n\nAlways run pytest before merging.\n")
    ledger = p.root / ".pi/LEDGER.md"
    ledger.parent.mkdir()
    ledger.write_text("- MUST: keep public CLI stable\n")
    (agent / "AGENTS.md").write_text("global pi\n")
    (p.root / "AGENTS.md").write_text("repo agents\n")
    (p.root / "CLAUDE.md").write_text("repo claude\n")
    wt = p.tmp / "wt"
    git(p.root, "worktree", "add", "-q", "-b", "orbit/wt", str(wt))

    data = json.loads(dev(p, "context", "--json", cwd=wt).stdout)
    assert [x["path"] for x in data["pi_memory"]] == [str(ledger), str(mem)]
    assert [x["path"] for x in data["instructions"]] == [
        str(agent / "AGENTS.md"), str(p.root / "AGENTS.md"), str(p.root / "CLAUDE.md")
    ]
    text = dev(p, "context", cwd=wt).stdout
    assert "## Pi-Sawtooth memory" in text and "Always run pytest" in text and "keep public CLI stable" in text


def test_custom_shared_instructions_replace_defaults_and_cap_at_twelve(project):
    p = project
    (p.root / "AGENTS.md").write_text("default\n")
    (p.home / "me.md").write_text("home\n")
    files = ["~/me.md", "~/me.md"]
    for i in range(13):
        f = p.root / f"note-{i}.md"
        f.write_text(f"note {i}\n")
        files.append(f.name)
    cfg = p.home / ".config/herdr-app/data/orbit/config.json"
    cfg.write_text(json.dumps({"shared_instructions": files}))

    data = json.loads(dev(p, "context", "--json").stdout)
    assert len(data["instructions"]) == 11
    assert data["instructions"][0]["path"] == str(p.home / "me.md")
    assert data["instructions_truncated"] is True

    cfg.write_text(json.dumps({"shared_instructions": []}))
    assert json.loads(dev(p, "context", "--json").stdout)["instructions"] == []


def test_state_and_legacy_memory_readonly_with_private_gitignore(project):
    p = project
    assert dev(p, "state", "--show").stdout == ""
    assert not (p.root / ".orbit").exists()

    # Removed orbit-dev memory subcommand is rejected; durable facts live in pi-sawtooth.
    assert dev(p, "memory", "show", check=False).returncode != 0

    handoff = p.tmp / "state.md"
    handoff.write_text("Active: t1\nNext: review\n")
    leads = p.home / ".config/herdr-app/data/orbit/leads.json"
    leads.write_text(json.dumps({"t9": {"root": str(p.root), "engine": "pi-bolt"}}))
    wt = p.tmp / "wt"
    git(p.root, "worktree", "add", "-q", "-b", "orbit/wt", str(wt))
    dev(p, "state", "--file", str(handoff), cwd=wt, HC_TERMINAL_ID="t9")

    # Pre-existing migrated .orbit/memory.md remains visible read-only in context.
    legacy = p.root / ".orbit/memory.md"
    legacy.write_text("Migrated legacy preference\n")

    shown = dev(p, "state", "--show").stdout
    assert "engine: pi-bolt\n\nActive: t1\nNext: review\n" in shown
    assert (p.root / ".orbit/lead-state.md").stat().st_mode & 0o777 == 0o600
    assert git(p.root, "status", "--porcelain") == ""

    data = json.loads(dev(p, "context", "--json").stdout)
    assert "Active: t1" in data["state"]["text"]
    assert data["memory"]["text"] == "Migrated legacy preference\n"
    printed = dev(p, "context").stdout
    assert "## Legacy .orbit/memory.md (read-only)" in printed


def test_context_truncates_and_rejects_symlinks_or_tracked_targets(project):
    p = project
    big = p.root / "AGENTS.md"
    big.write_text("a" * 9000)
    link = p.root / "CLAUDE.md"
    link.symlink_to(big)
    info = json.loads(dev(p, "context", "--json").stdout)["instructions"]
    assert info[0]["truncated"] is True and len(info[0]["text"].encode()) <= 8192
    assert "error" in info[1] and info[1]["text"] == ""

    too_big = p.tmp / "big.md"
    too_big.write_text("x" * 8192)
    assert dev(p, "state", "--file", str(too_big), check=False).returncode == 1

    tracked = p.root / ".orbit/lead-state.md"
    tracked.parent.mkdir(exist_ok=True)
    tracked.write_text("tracked\n")
    git(p.root, "add", "-f", ".orbit/lead-state.md")
    small = p.tmp / "ok.md"
    small.write_text("ok\n")
    res = dev(p, "state", "--file", str(small), check=False)
    assert res.returncode == 1 and "ignored by Git" in res.stderr
    assert tracked.read_text() == "tracked\n"


def test_context_excludes_session_snapshots_and_collapses_superseded_slots(project):
    p = project
    agent = p.home / ".pi/agent"
    root_sha8 = git(p.root, "rev-list", "--max-parents=0", "HEAD").strip()[:8]
    slug_dir = agent / "memory/memories" / f"repo-{root_sha8}"
    slug_dir.mkdir(parents=True)

    # Older durable MUST rule + superseded v1 decision + newer v2 decision in same slot
    must_rule = slug_dir / "20261220-080000-0001.md"
    must_rule.write_text("---\nid: 1\ntype: project\ntitle: MUST keep lockfile deterministic\n---\n\nRule body.\n")
    old_dec = slug_dir / "20261221-080000-0002.md"
    old_dec.write_text("---\nid: 2\ntype: project\nslot: auth-token\ntitle: DECISION use HS256\n---\n\nOld.\n")
    new_dec = slug_dir / "20261222-080000-0003.md"
    new_dec.write_text("---\nid: 3\ntype: project\nslot: auth-token\ntitle: DECISION use EdDSA\n---\n\nNew.\n")

    # Flood 15 newer ephemeral Dev worktree session handoffs & milestones
    for i in range(15):
        sess = slug_dir / f"20261228-12{i:04d}-sess.md"
        sess.write_text(
            f"---\nid: s{i}\ntype: session\nbranch: orbit/dev-{i:02d}\ntags: [handoff, auto-handoff]\n"
            f"title: Handoff (orbit/dev-{i:02d})\n---\n\nEphemeral dev trajectory {i}.\n"
        )

    data = json.loads(dev(p, "context", "--json").stdout)
    kept_paths = [x["path"] for x in data["pi_memory"]]
    assert kept_paths == [str(new_dec), str(must_rule)]
    joined = "\n".join(x["text"] for x in data["pi_memory"])
    assert "EdDSA" in joined and "MUST keep lockfile" in joined
    assert "HS256" not in joined and "Ephemeral dev trajectory" not in joined


def test_dev_feed_layers_sawtooth_overlay_and_preserves_dev_writes(project):
    p = project
    agent = p.home / ".pi/agent"
    root_sha8 = git(p.root, "rev-list", "--max-parents=0", "--all").strip()[:8]
    slug_dir = agent / "memory/memories" / f"repo-{root_sha8}"
    slug_dir.mkdir(parents=True)
    (slug_dir / "20261225-010000-must.md").write_text(
        "---\nid: m1\ntype: fact\ntitle: MUST run offline tests\n---\n\nKeep tests offline.\n"
    )
    wt = p.root / ".orbit/worktrees/dev1"
    wt.parent.mkdir(parents=True, exist_ok=True)
    git(p.root, "worktree", "add", "-q", "-b", "orbit/dev1", str(wt))

    probe = (
        "import json, os; print(json.dumps({"
        "'mem': os.environ.get('PI_SAWTOOTH_MEMORY_DIR'),"
        "'base': os.environ.get('PI_SAWTOOTH_BASE_MEMORY_DIR'),"
        "'rec': os.environ.get('PI_SAWTOOTH_PROJECT_DIR'),"
        "'bg': os.environ.get('PI_SAWTOOTH_DISABLE_BG_SYNC')"
        "}))"
    )
    res = dev(p, "_feed", "pi-bolt", "python3", "-c", probe, cwd=wt)
    info = json.loads(res.stdout.strip())
    assert info["bg"] == "1"
    overlay_mem = Path(info["mem"])
    assert overlay_mem != agent / "memory"
    assert Path(info["base"]) == agent / "memory"
    assert (overlay_mem / "memories").is_dir()

    # Dev writes inside overlay must survive subsequent _feed spawns (no destructive purge)
    dev_slug = overlay_mem / "memories" / f"repo-{root_sha8}"
    dev_slug.mkdir(parents=True, exist_ok=True)
    dev_fact = dev_slug / "20261229-010000-dev1.md"
    dev_fact.write_text("---\nid: d1\ntype: fact\ntitle: DECISION keep cache warm\n---\n\nBody.\n")
    dev(p, "_feed", "pi-bolt", "python3", "-c", probe, cwd=wt)
    assert dev_fact.is_file()


def test_promote_memory_copies_only_durable_facts_idempotently(project):
    p = project
    agent = p.home / ".pi/agent"
    root_sha8 = git(p.root, "rev-list", "--max-parents=0", "--all").strip()[:8]
    # Simulate a legacy renamed canonical project slug directory
    canonical_slug = agent / "memory/memories" / f"legacy-name-{root_sha8}"
    canonical_slug.mkdir(parents=True)
    (canonical_slug / "20261225-010000-base.md").write_text(
        "---\nid: b1\ntype: fact\ntitle: Base fact\n---\n\nBase.\n"
    )
    wt = p.root / ".orbit/worktrees/storage-tui"
    wt.parent.mkdir(parents=True, exist_ok=True)
    git(p.root, "worktree", "add", "-q", "-b", "orbit/storage-tui", str(wt))

    probe = "import os; print(os.environ['PI_SAWTOOTH_MEMORY_DIR'])"
    overlay_mem = Path(dev(p, "_feed", "pi-bolt", "python3", "-c", probe, cwd=wt).stdout.strip())
    overlay_proj = overlay_mem / "memories" / f"repo-{root_sha8}"
    overlay_proj.mkdir(parents=True, exist_ok=True)
    overlay_global = overlay_mem / "memories" / "_global"
    overlay_global.mkdir(parents=True, exist_ok=True)

    (overlay_proj / "20261229-020000-fact.md").write_text(
        "---\nid: f_dev1\ntype: fact\nslot: storage-key\ntitle: DECISION use btree index\n---\n\nFast.\n"
    )
    (overlay_proj / "20261229-030000-handoff.md").write_text(
        "---\nid: s_dev1\ntype: session\nbranch: orbit/storage-tui\ntags: [handoff]\ntitle: Handoff\n---\n\nEphemeral.\n"
    )
    (overlay_global / "20261229-040000-glob.md").write_text(
        "---\nid: g_dev1\ntype: fact\ntitle: MUST avoid unwrap in TUI\n---\n\nSafe.\n"
    )

    # Dry-run previews without modifying canonical store
    dry = json.loads(dev(p, "promote-memory", "storage-tui", "--dry-run", "--json").stdout)
    assert dry["dry_run"] is True
    assert sorted(item["id"] for item in dry["promoted"]) == ["f_dev1", "g_dev1"]
    assert not (canonical_slug / "20261229-020000-fact.md").exists()

    # Real promotion copies durable facts into canonical legacy slug + _global, skipping session handoffs
    real = json.loads(dev(p, "promote-memory", "storage-tui", "--json").stdout)
    assert sorted(item["id"] for item in real["promoted"]) == ["f_dev1", "g_dev1"]
    assert (canonical_slug / "20261229-020000-fact.md").is_file()
    assert not (canonical_slug / "20261229-030000-handoff.md").exists()
    assert (agent / "memory/memories/_global/20261229-040000-glob.md").is_file()

    # Second run is idempotent (even after worktree removal)
    git(p.root, "worktree", "remove", str(wt))
    again = json.loads(dev(p, "promote-memory", "storage-tui", "--json").stdout)
    assert again["promoted"] == []
    assert sorted(item["id"] for item in again["skipped"]) == ["f_dev1", "g_dev1"]
