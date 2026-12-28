"""Search archives (scalar, pareto, map-elites), EvoTrace cycle blocker, and novelty gate."""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import math
from pathlib import Path
import re
from typing import Any


_DIFF_FILE_RE = re.compile(r"^diff --git a/(.+?) b/(.+)$")
_NUMERIC_LITERAL_RE = re.compile(
    r"(?<![A-Za-z0-9_])[+-]?(?:0[xX][0-9a-fA-F]+|\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?(?![A-Za-z0-9_])"
)


def classify_diff_edit(diff_text: str) -> str:
    """Classify a unified diff as 'empty', 'hyperparameter_tuning', or 'structural' (arXiv:2605.20086)."""
    removed_raw: list[str] = []
    added_raw: list[str] = []
    in_hunk = False
    for line in (diff_text or "").splitlines():
        if _DIFF_FILE_RE.match(line):
            in_hunk = False
            continue
        if line.startswith("@@ "):
            in_hunk = True
            continue
        if not in_hunk:
            continue
        if line.startswith("-") and not line.startswith("--- "):
            body = line[1:].strip()
            if body and not body.startswith(("#", "//")):
                removed_raw.append(body)
        elif line.startswith("+") and not line.startswith("+++ "):
            body = line[1:].strip()
            if body and not body.startswith(("#", "//")):
                added_raw.append(body)

    if not removed_raw and not added_raw:
        return "empty"
    if len(removed_raw) != len(added_raw) or not removed_raw:
        return "structural"

    def _norm(s: str) -> str:
        collapsed = re.sub(r"\s+", " ", s).strip()
        return _NUMERIC_LITERAL_RE.sub("<NUM>", collapsed)

    norm_rem = [_norm(s) for s in removed_raw]
    norm_add = [_norm(s) for s in added_raw]
    has_num = any("<NUM>" in s for s in norm_rem) or any("<NUM>" in s for s in norm_add)
    if has_num and norm_rem == norm_add and removed_raw != added_raw:
        return "hyperparameter_tuning"
    return "structural"


def canonicalize_diff(diff_text: str) -> tuple[str, frozenset[str]]:
    """Strip hunk offsets/index metadata/trailing spaces to catch byte-identical re-introductions."""
    current_file = ""
    ordered: list[str] = []
    tokens: set[str] = set()
    in_hunk = False

    for line in (diff_text or "").splitlines():
        m = _DIFF_FILE_RE.match(line)
        if m:
            current_file = m.group(2).strip()
            in_hunk = False
            continue
        if line.startswith("@@ "):
            in_hunk = True
            continue
        if not in_hunk:
            continue
        if (line.startswith("+") and not line.startswith("+++ ")) or (
            line.startswith("-") and not line.startswith("--- ")
        ):
            sign = line[0]
            body = line[1:].rstrip()
            if not body:
                continue
            item = f"{current_file}:{sign}{body}"
            ordered.append(item)
            tokens.add(item)

    digest = hashlib.sha256("\n".join(ordered).encode("utf-8")).hexdigest()
    return digest, frozenset(tokens)


def jaccard_similarity(a: frozenset[str], b: frozenset[str]) -> float:
    if not a and not b:
        return 1.0
    union = a | b
    if not union:
        return 0.0
    return len(a & b) / len(union)


def pearson_correlation(a: list[float], b: list[float]) -> float | None:
    if len(a) != len(b) or len(a) < 2:
        return None
    n = len(a)
    mean_a = sum(a) / n
    mean_b = sum(b) / n
    num = 0.0
    da2 = 0.0
    db2 = 0.0
    for x, y in zip(a, b):
        dx = x - mean_a
        dy = y - mean_b
        num += dx * dy
        da2 += dx * dx
        db2 += dy * dy
    if da2 <= 1e-18 or db2 <= 1e-18:
        return None
    return max(-1.0, min(1.0, num / math.sqrt(da2 * db2)))


@dataclass(frozen=True)
class DeadEndRecord:
    diff_hash: str
    tokens: frozenset[str]
    parent_id: str
    reason: str
    iter_num: int
    summary: str = ""

    def to_json(self) -> dict[str, Any]:
        return {
            "diff_hash": self.diff_hash,
            "tokens": sorted(self.tokens),
            "parent_id": self.parent_id,
            "reason": self.reason,
            "iter_num": self.iter_num,
            "summary": self.summary,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> DeadEndRecord:
        return cls(
            diff_hash=str(data["diff_hash"]),
            tokens=frozenset(data.get("tokens") or ()),
            parent_id=str(data.get("parent_id") or ""),
            reason=str(data.get("reason") or ""),
            iter_num=int(data.get("iter_num") or 0),
            summary=str(data.get("summary") or ""),
        )


class DeadEndLedger:
    """Append-only ledger of failed/rejected diffs to block evolutionary cycling."""

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.records: list[DeadEndRecord] = []
        self._hashes: set[str] = set()

    @classmethod
    def load(cls, path: Path | str) -> DeadEndLedger:
        ledger = cls(path)
        if ledger.path.is_file():
            for line in ledger.path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = DeadEndRecord.from_json(json.loads(line))
                except Exception:
                    continue
                ledger.records.append(rec)
                ledger._hashes.add(rec.diff_hash)
        return ledger

    def record(
        self,
        diff_text: str,
        *,
        parent_id: str,
        reason: str,
        iter_num: int,
        summary: str = "",
    ) -> DeadEndRecord:
        diff_hash, tokens = canonicalize_diff(diff_text)
        rec = DeadEndRecord(
            diff_hash=diff_hash,
            tokens=tokens,
            parent_id=parent_id,
            reason=reason,
            iter_num=iter_num,
            summary=summary[:200],
        )
        self.records.append(rec)
        self._hashes.add(diff_hash)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec.to_json()) + "\n")
        return rec

    def check_cycle(
        self,
        diff_text: str,
        *,
        parent_id: str,
        reject_duplicate_diff: bool = True,
        max_similarity: float = 0.90,
    ) -> tuple[bool, str | None]:
        diff_hash, tokens = canonicalize_diff(diff_text)
        if reject_duplicate_diff and diff_hash in self._hashes:
            return False, "duplicate_diff"
        if tokens and max_similarity < 1.0:
            for rec in self.records:
                if rec.parent_id == parent_id and rec.tokens:
                    if jaccard_similarity(tokens, rec.tokens) >= max_similarity:
                        return False, "similar_dead_end"
        return True, None

    def recent_for_parent(self, parent_id: str, limit: int = 5) -> list[dict[str, Any]]:
        matches = [r for r in self.records if r.parent_id == parent_id]
        return [
            {"iter": r.iter_num, "reason": r.reason, "summary": r.summary, "diff_hash": r.diff_hash[:10]}
            for r in matches[-limit:]
        ]


@dataclass
class ArchiveEntry:
    entry_id: str
    parent_id: str | None
    commit: str
    branch: str | None
    primary: float
    metrics: dict[str, float]
    descriptors: dict[str, str]
    signature: list[float] | None
    diagnostics: str
    iter_num: int
    cost_usd: float
    visits: int = 0
    improvements: int = 0
    diff_hash: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "entry_id": self.entry_id,
            "parent_id": self.parent_id,
            "commit": self.commit,
            "branch": self.branch,
            "primary": self.primary,
            "metrics": dict(self.metrics),
            "descriptors": dict(self.descriptors),
            "signature": list(self.signature) if self.signature is not None else None,
            "diagnostics": self.diagnostics,
            "iter_num": self.iter_num,
            "cost_usd": self.cost_usd,
            "visits": self.visits,
            "improvements": self.improvements,
            "diff_hash": self.diff_hash,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ArchiveEntry:
        sig = data.get("signature")
        return cls(
            entry_id=str(data["entry_id"]),
            parent_id=data.get("parent_id"),
            commit=str(data["commit"]),
            branch=data.get("branch"),
            primary=float(data["primary"]),
            metrics={str(k): float(v) for k, v in (data.get("metrics") or {}).items()},
            descriptors={str(k): str(v) for k, v in (data.get("descriptors") or {}).items()},
            signature=[float(x) for x in sig] if sig is not None else None,
            diagnostics=str(data.get("diagnostics") or ""),
            iter_num=int(data.get("iter_num") or 0),
            cost_usd=float(data.get("cost_usd") or 0.0),
            visits=int(data.get("visits") or 0),
            improvements=int(data.get("improvements") or 0),
            diff_hash=str(data.get("diff_hash") or ""),
        )


@dataclass(frozen=True)
class InsertResult:
    accepted: bool
    reason: str
    new_cell: bool = False
    replaced_id: str | None = None


class SearchArchive:
    """Pluggable scalar, Pareto, or MAP-Elites quality-diversity archive."""

    def __init__(
        self,
        *,
        strategy: str = "scalar",
        higher_is_better: bool = True,
        map_elites_axes: list[str] | None = None,
        max_signature_correlation: float = 0.85,
        scalar_top_k: int = 8,
    ):
        self.strategy = strategy
        self.higher_is_better = higher_is_better
        self.map_elites_axes = list(map_elites_axes or [])
        self.max_signature_correlation = max_signature_correlation
        self.scalar_top_k = scalar_top_k
        self._entries: dict[str, ArchiveEntry] = {}
        self._cells: dict[str, str] = {}  # serialized cell key -> entry_id (for map-elites)

    def _better(self, a: float, b: float) -> bool:
        return a > b if self.higher_is_better else a < b

    def _cell_key(self, descriptors: dict[str, str]) -> str:
        return "|".join(f"{ax}={descriptors.get(ax, 'unknown')}" for ax in self.map_elites_axes)

    def _dominates(self, a: ArchiveEntry, b: ArchiveEntry) -> bool:
        keys = sorted(set(a.metrics.keys()) & set(b.metrics.keys()))
        if not keys:
            return self._better(a.primary, b.primary)
        strictly_better = False
        for k in keys:
            va, vb = a.metrics[k], b.metrics[k]
            if self._better(vb, va):
                return False
            if self._better(va, vb):
                strictly_better = True
        return strictly_better

    def elites(self) -> list[ArchiveEntry]:
        return sorted(
            self._entries.values(),
            key=lambda e: e.primary,
            reverse=self.higher_is_better,
        )

    def best(self) -> ArchiveEntry | None:
        items = self.elites()
        return items[0] if items else None

    def get(self, entry_id: str) -> ArchiveEntry | None:
        return self._entries.get(entry_id)

    def check_signature_novelty(self, signature: list[float] | None) -> tuple[bool, float | None]:
        if signature is None:
            return True, None
        max_corr: float | None = None
        for existing in self._entries.values():
            if existing.signature is None:
                continue
            corr = pearson_correlation(signature, existing.signature)
            if corr is None:
                continue
            if max_corr is None or corr > max_corr:
                max_corr = corr
            if corr > self.max_signature_correlation:
                return False, corr
        return True, max_corr

    def insert(self, entry: ArchiveEntry) -> InsertResult:
        if self.strategy == "map-elites":
            cell = self._cell_key(entry.descriptors)
            existing_id = self._cells.get(cell)
            if existing_id is None:
                self._cells[cell] = entry.entry_id
                self._entries[entry.entry_id] = entry
                return InsertResult(True, "new_cell", new_cell=True)
            existing = self._entries[existing_id]
            if self._better(entry.primary, existing.primary):
                del self._entries[existing_id]
                self._cells[cell] = entry.entry_id
                self._entries[entry.entry_id] = entry
                return InsertResult(True, "replaced_cell", new_cell=False, replaced_id=existing_id)
            return InsertResult(False, "worse_in_cell")

        if self.strategy == "pareto":
            for existing in self._entries.values():
                if self._dominates(existing, entry):
                    return InsertResult(False, "dominated")
            dominated_ids = [
                eid for eid, existing in self._entries.items()
                if self._dominates(entry, existing)
            ]
            for eid in dominated_ids:
                del self._entries[eid]
            self._entries[entry.entry_id] = entry
            return InsertResult(
                True,
                "pareto_frontier",
                new_cell=(len(dominated_ids) == 0),
                replaced_id=dominated_ids[0] if dominated_ids else None,
            )

        # scalar strategy
        cur_best = self.best()
        if cur_best is None:
            self._entries[entry.entry_id] = entry
            return InsertResult(True, "baseline", new_cell=True)
        if self._better(entry.primary, cur_best.primary):
            self._entries[entry.entry_id] = entry
            # Prune beyond top-K
            ordered = self.elites()
            for drop in ordered[self.scalar_top_k:]:
                del self._entries[drop.entry_id]
            return InsertResult(True, "new_best", new_cell=False, replaced_id=cur_best.entry_id)
        return InsertResult(False, "not_better")

    def select_parent(self, method: str = "ucb") -> ArchiveEntry:
        items = self.elites()
        if not items:
            raise ValueError("Cannot select parent from an empty archive")
        if method == "best" or len(items) == 1:
            return items[0]
        if method == "diverse":
            return min(items, key=lambda e: (e.visits, -e.primary if self.higher_is_better else e.primary))

        # UCB over archive elites: normalized quality + exploration bonus
        primaries = [e.primary for e in items]
        lo, hi = min(primaries), max(primaries)
        span = hi - lo if hi > lo else 1.0
        total_visits = sum(e.visits for e in items) + 1

        def ucb_score(e: ArchiveEntry) -> float:
            q = (e.primary - lo) / span if self.higher_is_better else (hi - e.primary) / span
            explore = math.sqrt(2.0 * math.log(total_visits + 1.0) / (e.visits + 1.0))
            return q + explore

        return max(items, key=ucb_score)

    def record_visit(self, entry_id: str, *, improved: bool = False) -> None:
        entry = self._entries.get(entry_id)
        if entry is not None:
            entry.visits += 1
            if improved:
                entry.improvements += 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "strategy": self.strategy,
            "higher_is_better": self.higher_is_better,
            "map_elites_axes": list(self.map_elites_axes),
            "max_signature_correlation": self.max_signature_correlation,
            "scalar_top_k": self.scalar_top_k,
            "cells": dict(self._cells),
            "entries": {eid: e.to_dict() for eid, e in self._entries.items()},
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SearchArchive:
        arch = cls(
            strategy=str(data.get("strategy") or "scalar"),
            higher_is_better=bool(data.get("higher_is_better", True)),
            map_elites_axes=list(data.get("map_elites_axes") or []),
            max_signature_correlation=float(data.get("max_signature_correlation", 0.85)),
            scalar_top_k=int(data.get("scalar_top_k", 8)),
        )
        arch._cells = {str(k): str(v) for k, v in (data.get("cells") or {}).items()}
        arch._entries = {
            str(eid): ArchiveEntry.from_dict(ed)
            for eid, ed in (data.get("entries") or {}).items()
        }
        return arch
