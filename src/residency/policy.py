"""Pure storage eviction policy; independent of filesystem and UI."""
from dataclasses import dataclass
import math


@dataclass(frozen=True)
class Candidate:
    name: str
    size: int
    hits: int = 0
    last_used: float = 0
    pinned: bool = False


def score(app: Candidate, now: float, half_life: float = 86400, *, cost_aware: bool = False) -> float:
    """Heuristic value per byte: recent + repeated use, normalized by size.

    A larger score means a stronger reason to retain. This is deliberately
    explainable, not a statistically calibrated probability. Half-life is
    configurable; use the clock units of the input trace.
    """
    age = max(0.0, now - app.last_used)
    recent = math.exp2(-age / half_life)
    value = 0.1 + recent * (1 + math.log1p(app.hits))
    # If restoration cost is proportional to bytes, benefit per byte
    # cancels the size term; retain high-utility large bundles as well.
    return value if cost_aware else value / max(app.size, 1)


def choose_victims(apps: list[Candidate], budget: int, now: float,
                   *, policy: str = "adaptive", half_life: float = 86400) -> list[Candidate]:
    if budget < 0:
        raise ValueError("budget must be non-negative")
    if half_life <= 0:
        raise ValueError("half-life must be positive")
    if policy not in {"adaptive", "cost-aware", "lru"}:
        raise ValueError("unknown policy")
    usage = sum(app.size for app in apps)
    unpinned = [app for app in apps if not app.pinned]
    if usage - sum(app.size for app in unpinned) > budget:
        raise ValueError("budget impossible: pinned or reserved applications exceed it")
    key = ((lambda a: (score(a, now, half_life, cost_aware=policy == "cost-aware"), a.last_used, a.name))
           if policy != "lru" else (lambda a: (a.last_used, a.name)))
    victims = []
    for app in sorted(unpinned, key=key):
        if usage <= budget:
            break
        victims.append(app)
        usage -= app.size
    return victims
