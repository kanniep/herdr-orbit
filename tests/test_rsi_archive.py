"""TDD Slice 3: Search archives (scalar/pareto/map-elites), cycle blocker, novelty gate, and UCB1 bandit."""
from pathlib import Path
import sys

import pytest

MOD_ROOT = Path(__file__).resolve().parents[1] / "mods" / "director"
if str(MOD_ROOT) not in sys.path:
    sys.path.insert(0, str(MOD_ROOT))

from rsi.archive import (  # noqa: E402
    ArchiveEntry,
    DeadEndLedger,
    SearchArchive,
    canonicalize_diff,
    pearson_correlation,
)
from rsi.bandit import Arm, ModelBandit  # noqa: E402


DIFF_A = (
    "diff --git a/src/a.py b/src/a.py\n"
    "index 111..222 100644\n"
    "--- a/src/a.py\n+++ b/src/a.py\n"
    "@@ -1,2 +1,2 @@\n"
    "-x = 1\n"
    "+x = 2\n"
)

# Same logical edit with shifted hunk line numbers and extra trailing whitespace
DIFF_A_SHIFTED = (
    "diff --git a/src/a.py b/src/a.py\n"
    "index 999..aaa 100644\n"
    "--- a/src/a.py\n+++ b/src/a.py\n"
    "@@ -10,2 +10,2 @@\n"
    "-x = 1  \n"
    "+x = 2\n"
)


def test_canonicalize_diff_and_dead_end_cycle_blocker(tmp_path):
    h1, t1 = canonicalize_diff(DIFF_A)
    h2, t2 = canonicalize_diff(DIFF_A_SHIFTED)
    assert h1 == h2
    assert t1 == t2

    ledger = DeadEndLedger(tmp_path / "dead_ends.jsonl")
    ledger.record(DIFF_A, parent_id="base", reason="gate_failed", iter_num=1)

    ok, why = ledger.check_cycle(DIFF_A_SHIFTED, parent_id="base")
    assert ok is False
    assert why == "duplicate_diff"

    # Reload from disk preserves cycle blocking
    reloaded = DeadEndLedger.load(tmp_path / "dead_ends.jsonl")
    ok2, why2 = reloaded.check_cycle(DIFF_A_SHIFTED, parent_id="base")
    assert ok2 is False and why2 == "duplicate_diff"
    assert len(reloaded.recent_for_parent("base")) == 1


def test_dead_end_similarity_blocks_near_duplicate_reintroduction(tmp_path):
    ledger = DeadEndLedger(tmp_path / "dead_ends.jsonl")
    base_diff = (
        "diff --git a/src/a.py b/src/a.py\n"
        "--- a/src/a.py\n+++ b/src/a.py\n@@ -1,10 +1,10 @@\n"
        + "".join(f"+line_{i} = {i}\n" for i in range(10))
    )
    near_diff = (
        "diff --git a/src/a.py b/src/a.py\n"
        "--- a/src/a.py\n+++ b/src/a.py\n@@ -1,10 +1,10 @@\n"
        + "".join(f"+line_{i} = {i}\n" for i in range(9))
        + "+line_9 = 999\n"
    )
    ledger.record(base_diff, parent_id="base", reason="slower", iter_num=1)
    # 9/11 = 0.818 -> allowed at 0.90, blocked at 0.80
    assert ledger.check_cycle(near_diff, parent_id="base", max_similarity=0.90)[0] is True
    ok, why = ledger.check_cycle(near_diff, parent_id="base", max_similarity=0.80)
    assert ok is False and why == "similar_dead_end"


def test_pearson_correlation_and_signature_novelty_gate():
    assert pearson_correlation([1, 2, 3, 4], [2, 4, 6, 8]) == pytest.approx(1.0)
    assert pearson_correlation([1, 1, 1], [1, 2, 3]) is None  # zero variance
    assert pearson_correlation([1, 2], [1, 2, 3]) is None  # mismatched lengths

    arch = SearchArchive(strategy="scalar", higher_is_better=True, max_signature_correlation=0.85)
    arch.insert(ArchiveEntry(
        entry_id="base", parent_id=None, commit="c0", branch=None,
        primary=1.0, metrics={"s": 1.0}, descriptors={}, signature=[1.0, 2.0, 3.0, 4.0],
        diagnostics="base", iter_num=0, cost_usd=0.0,
    ))
    ok_dup, corr = arch.check_signature_novelty([2.0, 4.0, 6.0, 8.0])
    assert ok_dup is False and corr == pytest.approx(1.0)

    # Negatively correlated / orthogonal signature is novel!
    ok_novel, _ = arch.check_signature_novelty([4.0, 1.0, 3.0, 2.0])
    assert ok_novel is True


def test_map_elites_archive_inserts_cells_replaces_and_persists():
    arch = SearchArchive(strategy="map-elites", higher_is_better=True, map_elites_axes=["fam", "size"])
    r0 = arch.insert(ArchiveEntry("base", None, "c0", None, 10.0, {}, {"fam": "a", "size": "s"}, None, "", 0, 0.0))
    assert r0.accepted and r0.new_cell

    # Better in same cell replaces base
    r1 = arch.insert(ArchiveEntry("e1", "base", "c1", "rsi/e1", 15.0, {}, {"fam": "a", "size": "s"}, None, "", 1, 0.1))
    assert r1.accepted and not r1.new_cell and r1.replaced_id == "base"

    # Worse in same cell rejected
    r2 = arch.insert(ArchiveEntry("e2", "e1", "c2", None, 12.0, {}, {"fam": "a", "size": "s"}, None, "", 2, 0.1))
    assert not r2.accepted

    # Lower score in a NEW cell is accepted!
    r3 = arch.insert(ArchiveEntry("e3", "e1", "c3", "rsi/e3", 8.0, {}, {"fam": "b", "size": "l"}, None, "", 3, 0.1))
    assert r3.accepted and r3.new_cell
    assert len(arch.elites()) == 2
    assert arch.best().entry_id == "e1"

    # Roundtrip persistence
    arch2 = SearchArchive.from_dict(arch.to_dict())
    assert len(arch2.elites()) == 2
    assert arch2.best().entry_id == "e1"


def test_pareto_archive_maintains_non_dominated_frontier():
    arch = SearchArchive(strategy="pareto", higher_is_better=True)
    # Two metrics: speed (higher=better), compact (higher=better)
    assert arch.insert(ArchiveEntry("e1", None, "c1", None, 10.0, {"speed": 10.0, "compact": 5.0}, {}, None, "", 1, 0.1)).accepted
    # Tradeoff point: slower, more compact -> both stay on frontier
    assert arch.insert(ArchiveEntry("e2", None, "c2", None, 8.0, {"speed": 6.0, "compact": 10.0}, {}, None, "", 2, 0.1)).accepted
    assert {e.entry_id for e in arch.elites()} == {"e1", "e2"}
    # Dominated by e1 -> rejected
    assert not arch.insert(ArchiveEntry("e3", None, "c3", None, 9.0, {"speed": 9.0, "compact": 4.0}, {}, None, "", 3, 0.1)).accepted
    # Dominates e1 -> replaces e1, keeps e2
    assert arch.insert(ArchiveEntry("e4", None, "c4", None, 12.0, {"speed": 12.0, "compact": 6.0}, {}, None, "", 4, 0.1)).accepted
    assert {e.entry_id for e in arch.elites()} == {"e2", "e4"}


def test_ucb_parent_selection_balances_quality_and_visits():
    arch = SearchArchive(strategy="map-elites", higher_is_better=True, map_elites_axes=["fam"])
    arch.insert(ArchiveEntry("e1", None, "c1", None, 20.0, {}, {"fam": "a"}, None, "", 1, 0.1))
    arch.insert(ArchiveEntry("e2", None, "c2", None, 18.0, {}, {"fam": "b"}, None, "", 2, 0.1))

    # First pick visits e1 or e2; after repeatedly visiting e1, UCB must eventually explore e2
    picked = []
    for _ in range(6):
        p = arch.select_parent("ucb")
        arch.record_visit(p.entry_id)
        picked.append(p.entry_id)
    assert "e1" in picked and "e2" in picked


def test_bandit_ucb1_tries_each_arm_then_favors_higher_reward_per_dollar():
    bandit = ModelBandit([
        Arm("cheap/m1", "medium", "explore"),
        Arm("flagship/m2", "high", "exploit"),
    ])
    # First 2 pulls visit both arms once
    a1 = bandit.select(1, strategy="ucb1")
    bandit.update(a1.key, delta_primary=5.0, cost_usd=0.05)  # reward = 100/$
    a2 = bandit.select(2, strategy="ucb1")
    assert a2.key != a1.key
    bandit.update(a2.key, delta_primary=0.5, cost_usd=0.50)  # reward = 1/$

    # Subsequent pulls strongly prefer the high-ROI arm
    picks = [bandit.select(i, strategy="ucb1").key for i in range(3, 10)]
    assert picks.count(a1.key) > picks.count(a2.key)

    # Serialization roundtrip
    restored = ModelBandit.from_dict(bandit.to_dict())
    assert restored.stats[a1.key].pulls == 1
    assert restored.stats[a1.key].total_reward == pytest.approx(100.0)


def test_classify_diff_edit_distinguishes_hyperparameter_tuning_vs_structural():
    from rsi.archive import classify_diff_edit

    assert classify_diff_edit("") == "empty"
    hp_diff = "\n".join([
        "diff --git a/src/algo.py b/src/algo.py",
        "--- a/src/algo.py",
        "+++ b/src/algo.py",
        "@@ -1,2 +1,2 @@",
        "-LR = 1e-3",
        "-BATCH = 32",
        "+LR = 3.5e-4",
        "+BATCH = 64",
    ])
    assert classify_diff_edit(hp_diff) == "hyperparameter_tuning"

    struct_diff = "\n".join([
        "diff --git a/src/algo.py b/src/algo.py",
        "--- a/src/algo.py",
        "+++ b/src/algo.py",
        "@@ -1,1 +1,2 @@",
        "-return sorted(items)[:k]",
        "+import heapq",
        "+return heapq.nlargest(k, items)",
    ])
    assert classify_diff_edit(struct_diff) == "structural"
