"""Bandit model & effort router optimizing improvement-per-dollar across Pi-Bolt models."""
from __future__ import annotations

from dataclasses import dataclass
import math
import random
from typing import Any

from rsi.config import ModelsConfig


@dataclass(frozen=True)
class Arm:
    model: str
    effort: str
    role: str = "exploit"  # "explore" | "exploit"

    @property
    def key(self) -> str:
        return f"{self.role}:{self.model}:{self.effort}"


@dataclass
class ArmStats:
    pulls: int = 0
    total_reward: float = 0.0
    total_cost: float = 0.0
    sum_sq: float = 0.0

    @property
    def mean(self) -> float:
        return self.total_reward / self.pulls if self.pulls else 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "pulls": self.pulls,
            "total_reward": self.total_reward,
            "total_cost": self.total_cost,
            "sum_sq": self.sum_sq,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ArmStats:
        return cls(
            pulls=int(data.get("pulls") or 0),
            total_reward=float(data.get("total_reward") or 0.0),
            total_cost=float(data.get("total_cost") or 0.0),
            sum_sq=float(data.get("sum_sq") or 0.0),
        )


def arms_from_config(models_cfg: ModelsConfig, default_model: str | None = None) -> list[Arm]:
    arms: list[Arm] = []
    exp_eff = models_cfg.efforts.get("explore", "medium")
    xpl_eff = models_cfg.efforts.get("exploit", "high")
    for m in models_cfg.explore:
        arms.append(Arm(model=m, effort=exp_eff, role="explore"))
    for m in models_cfg.exploit:
        arms.append(Arm(model=m, effort=xpl_eff, role="exploit"))
    if not arms and default_model:
        arms.append(Arm(model=default_model, effort=xpl_eff, role="exploit"))
    return arms


class ModelBandit:
    """UCB1 / Thompson / fixed bandit over (model, effort) arms."""

    def __init__(self, arms: list[Arm], *, c: float = 1.414, seed: int | None = None):
        if not arms:
            raise ValueError("ModelBandit requires at least one arm")
        self.arms: list[Arm] = list(arms)
        self.c = c
        self._rng = random.Random(seed)
        self.stats: dict[str, ArmStats] = {a.key: ArmStats() for a in self.arms}

    def select(
        self,
        step: int,
        *,
        strategy: str = "ucb1",
        explore_ratio: float = 0.35,
    ) -> Arm:
        if strategy == "fixed":
            explore_arms = [a for a in self.arms if a.role == "explore"]
            exploit_arms = [a for a in self.arms if a.role == "exploit"]
            if explore_arms and exploit_arms:
                cycle = max(1, round(1.0 / max(explore_ratio, 0.05)))
                if step % cycle == 0:
                    return explore_arms[(step // cycle) % len(explore_arms)]
                return exploit_arms[step % len(exploit_arms)]
            return self.arms[step % len(self.arms)]

        # Always sample any untried arm first
        for arm in self.arms:
            if self.stats[arm.key].pulls == 0:
                return arm

        total_pulls = sum(s.pulls for s in self.stats.values())

        if strategy == "thompson":
            best_arm = self.arms[0]
            best_sample = -float("inf")
            for arm in self.arms:
                st = self.stats[arm.key]
                var = max(1e-4, (st.sum_sq / st.pulls) - (st.mean ** 2))
                std = math.sqrt(var / max(1, st.pulls))
                sample = self._rng.gauss(st.mean, max(std, 0.1))
                if sample > best_sample:
                    best_sample = sample
                    best_arm = arm
            return best_arm

        # UCB1
        def ucb(arm: Arm) -> float:
            st = self.stats[arm.key]
            return st.mean + self.c * math.sqrt(math.log(total_pulls + 1.0) / st.pulls)

        return max(self.arms, key=ucb)

    def update(
        self,
        arm_key: str,
        *,
        delta_primary: float,
        cost_usd: float,
        new_cell: bool = False,
    ) -> float:
        reward = (max(0.0, delta_primary) / max(cost_usd, 0.02)) + (0.25 if new_cell else 0.0)
        st = self.stats.setdefault(arm_key, ArmStats())
        st.pulls += 1
        st.total_reward += reward
        st.total_cost += max(0.0, cost_usd)
        st.sum_sq += reward * reward
        return reward

    def to_dict(self) -> dict[str, Any]:
        return {
            "c": self.c,
            "arms": [{"model": a.model, "effort": a.effort, "role": a.role} for a in self.arms],
            "stats": {k: v.to_dict() for k, v in self.stats.items()},
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ModelBandit:
        arms = [Arm(a["model"], a["effort"], a.get("role", "exploit")) for a in data["arms"]]
        bandit = cls(arms, c=float(data.get("c", 1.414)))
        for k, v in (data.get("stats") or {}).items():
            bandit.stats[k] = ArmStats.from_dict(v)
        return bandit
