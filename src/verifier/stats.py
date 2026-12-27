"""How sure a score is, and a difference between two programs that met the same units.

Two programs' rows are compared unit by unit, which cancels what the units share: the standard
error is that of the differences. Units that share a group are resampled together. The bootstrap is
seeded, so the same rows give the same numbers everywhere.
"""

from __future__ import annotations

import math
import random
from array import array
from collections.abc import Callable, Mapping, Sequence
from typing import Any

# The standard normal's 95th and 97.5th percentiles, and its 80th.
ONE_SIDED, TWO_SIDED, POWER = 1.6448536269514722, 1.959963984540054, 0.8416212335729143


def marginal_summary(rows: Sequence[Mapping[str, float]], compare: str) -> dict[str, float]:
    """The mean of `compare` over the rows, its sample standard deviation and the mean's standard
    error. A single row has no sampling error to speak of: both are 0."""
    if not rows:
        raise ValueError("no rows to summarise")
    values = [float(row[compare]) for row in rows]
    mean = math.fsum(values) / len(values)
    std = _std(values)
    return {"mean": mean, "std": std, "standard_error": std / math.sqrt(len(values))}


def _std(values: Sequence[float]) -> float:
    if len(values) < 2:
        return 0.0
    mean = math.fsum(values) / len(values)
    return math.sqrt(math.fsum((value - mean) ** 2 for value in values) / (len(values) - 1))


def paired_values(
    candidate: Sequence[float],
    baseline: Sequence[float],
    *,
    higher_is_better: bool = True,
    groups: Sequence[Any] | None = None,
    draws: int = 1000,
    seed: int = 20261106,
) -> dict[str, Any]:
    """How the candidate's values differ from the baseline's on the same units, a positive `delta`
    always being the candidate's gain. `paired_se` is exact, clustered by `groups` where units
    share one; `ci95` and `p_greater`, the share of draws in which the candidate gains, are a
    bootstrap's."""
    sign = 1.0 if higher_is_better else -1.0
    gains = _gains(candidate, baseline, sign)
    clusters = _clusters(groups, len(gains))
    delta = math.fsum(gains) / len(gains)
    sums = array("d", (math.fsum(gains[index] for index in cluster) for cluster in clusters))
    sizes = array("d", map(len, clusters))
    # The mean is a ratio of two sums over clusters, so a cluster's error is what it adds to the
    # total beyond its size's share. With one unit a cluster this is the sample's own.
    count = len(clusters)
    spread = math.fsum((s - n * delta) ** 2 for s, n in zip(sums, sizes, strict=True))
    error = math.sqrt(count / (count - 1) * spread) / len(gains) if count > 1 else 0.0

    def drawn(generator: random.Random) -> float:
        if count == len(gains):
            return sum(generator.choices(sums, k=count)) / count
        picked = generator.choices(range(count), k=count)
        return sum([sums[index] for index in picked]) / sum([sizes[index] for index in picked])

    return _paired(gains, delta, error, count, drawn, draws, seed)


def paired_comparison(
    candidate_rows: Sequence[Mapping[str, float]],
    baseline_rows: Sequence[Mapping[str, float]],
    *,
    compare: str,
    score_fn: Callable[[list], float] | None = None,
    higher_is_better: bool = True,
    groups: Sequence[Any] | None = None,
    draws: int = 1000,
    seed: int = 20261106,
) -> dict[str, Any]:
    """Two programs' rows on the same units, compared by the mean of `compare` (`paired_values`),
    or, given the task's `score_fn`, by the score itself, whatever it makes of the rows: each draw
    then scores both programs on the same resampled units, and `paired_se` is the draws' spread."""
    values = [float(row[compare]) for row in candidate_rows]
    others = [float(row[compare]) for row in baseline_rows]
    if score_fn is None:
        return paired_values(
            values,
            others,
            higher_is_better=higher_is_better,
            groups=groups,
            draws=draws,
            seed=seed,
        )
    sign = 1.0 if higher_is_better else -1.0
    gains = _gains(values, others, sign)
    clusters = _clusters(groups, len(gains))

    def gain(units: Sequence[int]) -> float:
        ours = float(score_fn([candidate_rows[index] for index in units]))
        return sign * (ours - float(score_fn([baseline_rows[index] for index in units])))

    def drawn(generator: random.Random) -> float:
        picked = generator.choices(clusters, k=len(clusters))
        return gain([index for cluster in picked for index in cluster])

    return _paired(gains, gain(range(len(gains))), None, len(clusters), drawn, draws, seed)


def _gains(candidate: Sequence[float], baseline: Sequence[float], sign: float) -> list[float]:
    """Each unit's gain, for two vectors of the same units."""
    if len(candidate) != len(baseline) or not len(candidate):
        raise ValueError(
            f"a paired comparison needs the same units, one or more: {len(candidate)} against "
            f"{len(baseline)}"
        )
    for value in (*candidate, *baseline):
        if isinstance(value, bool) or not math.isfinite(value):
            raise ValueError(f"{value!r} is no finite number")
    return [
        sign * (float(ours) - float(theirs))
        for ours, theirs in zip(candidate, baseline, strict=True)
    ]


def _clusters(groups: Sequence[Any] | None, count: int) -> list[list[int]]:
    """The units of each group, in order; a unit with no group is one of its own."""
    if groups is None:
        return [[index] for index in range(count)]
    if len(groups) != count:
        raise ValueError(f"{len(groups)} groups for {count} units")
    found: dict[Any, list[int]] = {}
    for index, group in enumerate(groups):
        found.setdefault((index,) if group is None else (group, None), []).append(index)
    return list(found.values())


def _paired(
    gains: list[float],
    delta: float,
    error: float | None,
    clusters: int,
    drawn: Callable[[random.Random], float],
    draws: int,
    seed: int,
) -> dict[str, Any]:
    counted = {
        "wins": sum(gain > 0 for gain in gains),
        "ties": sum(gain == 0 for gain in gains),
        "losses": sum(gain < 0 for gain in gains),
        "units": len(gains),
    }
    if clusters == 1:
        # One draw of the world: nothing to resample, and no error to state.
        sure = 1.0 if delta > 0 else 0.5 if delta == 0 else 0.0
        return {
            "delta": delta,
            "paired_se": 0.0,
            "ci95": [delta, delta],
            "p_greater": sure,
        } | counted
    generator = random.Random(seed)
    boot = array("d", sorted(drawn(generator) for _ in range(draws)))
    return {
        "delta": delta,
        "paired_se": _std(boot) if error is None else error,
        "ci95": [_quantile(boot, 0.025), _quantile(boot, 0.975)],
        "p_greater": sum(gain > 0 for gain in boot) / draws,
    } | counted


def _quantile(ordered: Sequence[float], share: float) -> float:
    at = share * (len(ordered) - 1)
    low = int(at)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (at - low) * (ordered[high] - ordered[low])


def mde_80(se: float, *, two_sided: bool = False) -> float:
    """The least true difference that a comparison of standard error `se` finds four times in
    five, at the 5% level."""
    return ((TWO_SIDED if two_sided else ONE_SIDED) + POWER) * se
