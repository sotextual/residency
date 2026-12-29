import unittest
from residency.policy import Candidate, choose_victims, score
from residency.benchmark import benchmark, replay, workload


class PolicyTests(unittest.TestCase):
    def test_lru_evicts_oldest(self):
        a = Candidate("a", 30, last_used=1)
        b = Candidate("b", 30, last_used=2)
        self.assertEqual(choose_victims([a, b], 30, 3, policy="lru"), [a])

    def test_adaptive_prefers_smaller_bundle_when_usage_equal(self):
        a = Candidate("a", 10, 3, 100)
        b = Candidate("b", 100, 3, 100)
        self.assertGreater(score(a, 101), score(b, 101))
        self.assertEqual(choose_victims([a, b], 10, 101), [b])

    def test_cost_aware_retention_equal_for_same_use(self):
        self.assertEqual(score(Candidate("a", 10, 3, 100), 101, cost_aware=True),
                         score(Candidate("b", 100, 3, 100), 101, cost_aware=True))

    def test_pinned_never_selected(self):
        a = Candidate("a", 20, pinned=True)
        b = Candidate("b", 20)
        self.assertEqual(choose_victims([a, b], 20, 10), [b])
        with self.assertRaises(ValueError):
            choose_victims([a, b], 19, 10)

    def test_no_eviction_if_under_budget(self):
        self.assertEqual(choose_victims([Candidate("a", 1)], 1, 1), [])

    def test_bad_inputs(self):
        for kwargs in ({"policy": "not-a-policy"}, {"half_life": 0}):
            with self.assertRaises(ValueError):
                choose_victims([], 0, 0, **kwargs)
        with self.assertRaises(ValueError):
            choose_victims([], -1, 0)

    def test_trace_reproducible(self):
        self.assertEqual(workload(42, 100), workload(42, 100))
        self.assertEqual(benchmark(), benchmark())

    def test_benchmark_never_exceeds_budget(self):
        for row in benchmark(requests=300)["results"]:
            self.assertLessEqual(row["peak_resident_mib"], row["budget_mib"])
            self.assertEqual(row["hits"] + row["misses"], row["requests"])

    def test_oversize_request_is_explicitly_uncacheable(self):
        r = replay({"a": 20}, ["a", "a"], 10, "adaptive")
        self.assertEqual(r["uncacheable"], 2)
        self.assertEqual(r["peak_resident_mib"], 0)
