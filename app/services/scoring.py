"""Deterministic fit score. Plain Python: the same inputs always give the same number.

Matched = 1, Weak = 0.5, Missing = 0. Must-have 70, nice-to-have 20, domain 10.
An empty category's weight is shared among the remaining categories in proportion.
"""
from collections.abc import Iterable
from dataclasses import dataclass

WEIGHTS = {"must": 70.0, "nice": 20.0, "domain": 10.0}
STATUS_VALUE = {"matched": 1.0, "weak": 0.5, "missing": 0.0}


@dataclass(frozen=True)
class CategoryScore:
    category: str
    weight: float  # effective weight after redistribution
    ratio: float  # 0..1
    count: int

    @property
    def points(self) -> float:
        return self.weight * self.ratio


@dataclass(frozen=True)
class ScoreBreakdown:
    total: float
    categories: dict[str, CategoryScore]


def _effective_weights(present: set[str]) -> dict[str, float]:
    if not present:
        return {}
    base = sum(WEIGHTS[c] for c in present)
    return {c: WEIGHTS[c] * 100.0 / base for c in present}


def score(items: Iterable[tuple[str, str]]) -> ScoreBreakdown:
    """items: (category, status) pairs. Returns the 0-100 score and its breakdown."""
    sums: dict[str, float] = {}
    counts: dict[str, int] = {}
    for category, status in items:
        if category not in WEIGHTS:
            raise ValueError(f"unknown category: {category}")
        if status not in STATUS_VALUE:
            raise ValueError(f"unknown status: {status}")
        sums[category] = sums.get(category, 0.0) + STATUS_VALUE[status]
        counts[category] = counts.get(category, 0) + 1

    weights = _effective_weights(set(counts))
    cats = {
        c: CategoryScore(c, weights[c], sums[c] / counts[c], counts[c])
        for c in counts
    }
    total = round(sum(cs.points for cs in cats.values()), 1)
    return ScoreBreakdown(total=total, categories=cats)


def effective_statuses(matches: list[dict], claimed: set[str]) -> list[tuple[str, str]]:
    """Apply Claim decisions: a skill the user proved counts as matched."""
    out = []
    for m in matches:
        status = "matched" if m["skill"].lower() in claimed else m["status"]
        out.append((m["category"], status))
    return out


def projected_score(matches: list[dict], claimed: set[str]) -> float:
    """Score if every weak must-have were also proven: the 'what you could reach' number."""
    extra = {m["skill"].lower() for m in matches if m["category"] == "must" and m["status"] == "weak"}
    return score(effective_statuses(matches, claimed | extra)).total
