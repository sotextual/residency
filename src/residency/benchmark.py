"""Reproducible synthetic workload for comparison with LRU.

This simulates logical bundle sizes and requests, not filesystem speed or
a real phone workload. No network, files, or personal telemetry are used.
"""
from dataclasses import replace
import itertools
import random
from .policy import Candidate, choose_victims


def workload(seed=42, requests=2000):
    rng = random.Random(seed)
    sizes = [20, 30, 45, 60, 100, 150, 200, 250, 400, 600, 700, 900]
    names = [f"app-{i:02}" for i in range(len(sizes))]
    # Six-hour-equivalent phases; changing preferences plus infrequent bursts.
    trace = []
    for t in range(requests):
        phase = (t // 250) % 4
        weights = [1 + (9 if ((i + 3 * phase) % 12) < 4 else 0) for i in range(12)]
        if t % 17 == 0:
            trace.append(names[rng.randrange(len(names))])
        else:
            trace.append(rng.choices(names, weights=weights, k=1)[0])
    return dict(zip(names, sizes)), trace


def replay(sizes, trace, budget, policy):
    resident = set()
    stats = {name: Candidate(name, size) for name, size in sizes.items()}
    hits = misses = restored = evictions = peak = total = uncacheable = 0
    for now, name in enumerate(trace, start=1):
        if name in resident:
            hits += 1
        else:
            misses += 1
            restored += sizes[name]  # logical bytes (MiB in the synthetic workload)
            if sizes[name] > budget:
                uncacheable += 1  # bypass: cannot hold this item at this budget
            else:
                candidates = [stats[n] for n in resident] + [replace(stats[name], pinned=True)]
                victims = choose_victims(candidates, budget, now, policy=policy, half_life=100)
                for victim in victims:
                    resident.remove(victim.name)
                    evictions += 1
                resident.add(name)
        stats[name] = replace(stats[name], hits=stats[name].hits + 1, last_used=now)
        used = sum(sizes[n] for n in resident)
        assert used <= budget
        total += used
        peak = max(peak, used)
    count = len(trace)
    return {"policy": policy, "budget_mib": budget, "requests": count,
            "hits": hits, "misses": misses,
            "hit_rate": round(hits / max(count, 1), 4),
            "restored_mib": restored, "evictions": evictions, "uncacheable": uncacheable,
            "peak_resident_mib": peak, "mean_resident_mib": round(total / max(count, 1), 2)}


def benchmark(seed=42, requests=2000, budgets=(1024, 1536, 2048)):
    if requests <= 0 or any(b < 0 for b in budgets):
        raise ValueError("requests must be positive and budgets non-negative")
    sizes, trace = workload(seed, requests)
    return {"schema": 1, "seed": seed, "workload": "synthetic phase-shifted requests",
            "total_bundle_mib": sum(sizes.values()),
            "note": "logical sizes, not hardware measurements",
            "results": [replay(sizes, trace, b, p)
                        for b, p in itertools.product(budgets, ("lru", "adaptive", "cost-aware"))]}
