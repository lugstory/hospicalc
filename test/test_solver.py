# Author: Lukas Hess (hess@spsejecna.cz), SPSE Jecna – school project PV, 2026
"""Solver tests. Run from the project folder: python -m unittest discover -s test -v"""
import json
import os
import random
import sys
import unittest
from itertools import combinations, product

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(PROJECT, "src"))
import main  # noqa: E402
import solver  # noqa: E402
from config import Config  # noqa: E402


def data(name):
    """Loads an example configuration as a dictionary, so that a test can change it."""
    with open(os.path.join(PROJECT, "config", name + ".json"), encoding="utf-8") as f:
        return json.load(f)


def all_solutions(cfg):
    """All solutions as a sorted list of strings (so they can be compared)."""
    return sorted(str(s) for s in solver.search(cfg, []))


def brute_force(cfg):
    """Goes through every possible assignment of doctors to slots and keeps those that pass the check."""
    options = [list(combinations(cfg.names, count)) for _, _, count in cfg.slots]
    return sorted(str(list(s)) for s in product(*options) if is_correct(cfg, s))


def is_correct(cfg, s):
    """Independent check of the WHOLE schedule, written differently from the solver (no pruning).
    s[2 * day] is the day shift and s[2 * day + 1] the night shift."""
    for day in range(cfg.days):
        if set(s[2 * day]) & set(s[2 * day + 1]):
            return False  # two shifts in one day
    for rule in cfg.rules:
        kind = type(rule).__name__
        if kind in ("Max", "Min") and not counts_ok(cfg, s, rule, kind):
            return False
        if kind == "MaxInARow" and not in_a_row_ok(cfg, s, rule):
            return False
        for i, people in enumerate(s):
            day, shift = i // 2, "DN"[i % 2]
            if not rule.applies(day, shift):
                continue
            affected = set(people) & rule.who
            if kind == "Cannot" and affected:
                return False
            if kind == "NotTogether" and len(affected) > 1:
                return False
            if kind == "Qualification" and people and \
                    len([x for x in people if rule.qualification in cfg.doctors[x]]) < rule.count:
                return False
            if kind == "OnlyWith" and any(not (set(people) - {x}) & set(rule.partners) for x in affected):
                return False
            if kind == "NoDayAfterNight" and shift == "D" and day > 0 and affected & set(s[i - 1]):
                return False
    return True


def counts_ok(cfg, s, rule, kind):
    """Max / Min: counts the shifts of each doctor in each period."""
    length = 7 if rule.period == "week" else cfg.days
    for start in range(0, cfg.days, length):
        for x in rule.who:
            count = 0
            for i, people in enumerate(s):
                if start <= i // 2 < start + length and rule.applies(i // 2, "DN"[i % 2]) and x in people:
                    count += 1
            if (kind == "Max" and count > rule.count) or (kind == "Min" and count < rule.count):
                return False
    return True


def in_a_row_ok(cfg, s, rule):
    """MaxInARow: looks for the longest run of working days."""
    for x in rule.who:
        run = 0
        for day in range(cfg.days):
            works = (x in s[2 * day] and "D" in rule.shifts) or (x in s[2 * day + 1] and "N" in rule.shifts)
            run = run + 1 if works else 0
            if run > rule.count and day in rule.days:
                return False
    return True


def random_rule(rng, names):
    a, b = rng.sample(names, 2)
    return rng.choice([
        {"type": "cannot", "who": [a], "days": [rng.randint(1, 3)]},
        {"type": "cannot", "who": [a], "shift": "D"},
        {"type": "max", "who": [a], "count": rng.randint(0, 2)},
        {"type": "min", "who": [a], "count": rng.randint(1, 2), "shift": "N"},
        {"type": "qualification", "qualification": "surgery", "count": 1},
        {"type": "not_together", "who": [a, b]},
        {"type": "only_with", "who": [a], "with": [b]},
        {"type": "max_in_a_row", "who": [a], "count": rng.randint(1, 2)},
        {"type": "no_day_after_night"},
    ])


class TestSolver(unittest.TestCase):
    def test_vo1_exactly_four_solutions(self):
        cfg = Config(data("VO1"))
        self.assertEqual(len(all_solutions(cfg)), 4)  # 2 options per day, 2 days => 2 * 2
        self.assertEqual(all_solutions(cfg), brute_force(cfg))

    def test_same_as_brute_force(self):
        rng = random.Random(1)  # fixed seed => the test is repeatable
        names = ["A", "B", "C", "D"]
        for attempt in range(40):
            doctors = {}
            for x in names:
                doctors[x] = ["surgery"] if rng.random() < 0.5 else []
            rules = [random_rule(rng, names) for _ in range(rng.randint(1, 4))]
            cfg = Config({"days": 3, "first_day": "Sa", "doctors": doctors, "rules": rules,
                          "staffing": [{"count": 1}, {"shift": "D", "count": rng.randint(1, 2)}]})
            with self.subTest(attempt=attempt, rules=rules):
                self.assertEqual(all_solutions(cfg), brute_force(cfg))

    def test_split_loses_or_doubles_nothing(self):
        cfg = Config({**data("VU3"), "days": 2})
        by_tasks = []
        for prefix in solver.split(cfg, 50):
            by_tasks += [str(s) for s in solver.search(cfg, prefix)]
        self.assertEqual(all_solutions(cfg), sorted(by_tasks))

    def test_r5x_has_no_solution(self):
        cfg = Config(data("R5X"))
        self.assertEqual(solver.split(cfg, 32), [])
        self.assertEqual(len(solver.missing_doctors(cfg)), 1)  # the problem is on Friday

    def test_invalid_configuration(self):
        base = {"days": 2, "doctors": {"A": [], "B": []}, "staffing": [{"count": 1}]}
        errors = [{"days": 0}, {"mode": "fast"}, {"doctors": {}}, {"staffing": [{"count": 3}]},
                  {"rules": [{"type": "unknown"}]},
                  {"rules": [{"type": "cannot", "who": ["X"]}]},
                  {"rules": [{"type": "cannot", "days": ["Monday"]}]},
                  {"rules": [{"type": "max", "who": ["A"]}]},
                  {"day": 2}, {"staffing": [{"count": 1, "shifts": "D"}]},  # typos in keys
                  {"rules": [{"type": "cannot", "day": [1]}]},
                  {"staffing": [1]}, {"staffing": {}}, {"staffing": None},  # wrong types
                  {"rules": None}, {"rules": [1]}, {"rules": [{"type": []}]},
                  {"rules": [{"type": "cannot", "who": [["A"]]}]},
                  {"doctors": {"A": None, "B": []}}]
        for error in errors:
            with self.subTest(error=error):
                with self.assertRaises(ValueError):
                    Config({**base, **error})


class TestParallel(unittest.TestCase):
    def run_all(self, cfg):
        run = main.Run(cfg, output=lambda text: None)
        run.start()
        run.collector.join(timeout=60)
        return run

    def test_vo1_with_four_processes(self):
        run = self.run_all(Config(data("VO1")))  # more processes than tasks
        self.assertEqual(run.solution_count(), 4)
        self.assertEqual(len(run.solutions), 4)
        self.assertTrue(run.complete)

    def test_parallel_same_as_serial(self):
        cfg = Config({**data("VT2"), "days": 4, "processes": 3})
        run = self.run_all(cfg)
        self.assertTrue(run.complete)
        self.assertEqual(run.solution_count(), len(all_solutions(cfg)))

    def test_limit_returns_exactly_n(self):
        run = self.run_all(Config({**data("VT2"), "mode": "limit", "n": 7}))
        self.assertEqual(run.solution_count(), 7)
        self.assertEqual(len(run.solutions), 7)
        self.assertFalse(run.complete)

    def test_timeout_stops_the_computation(self):
        run = self.run_all(Config({**data("VT2"), "mode": "timeout", "timeout": 1}))
        self.assertTrue(run.finished)
        self.assertFalse(run.complete)
        self.assertLess(run.time, 3)

    def test_timeout_works_in_a_large_hospital(self):
        doctors = {f"L{i:02}": [] for i in range(20)}  # 4 of 20 doctors = 4845 combinations per shift
        run = self.run_all(Config({"days": 14, "processes": 2, "mode": "timeout", "timeout": 1,
                                   "doctors": doctors, "staffing": [{"count": 4}],
                                   "rules": [{"type": "no_day_after_night"}, {"type": "max_in_a_row", "count": 3},
                                             {"type": "max", "count": 6, "period": "week"}]}))
        self.assertTrue(run.finished)
        self.assertLess(run.time, 3)


if __name__ == "__main__":
    unittest.main()
