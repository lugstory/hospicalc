# Author: Lukas Hess (hess@spsejecna.cz), SPSE Jecna – school project PV, 2026
"""Backtracking search and splitting the work into independent tasks."""
from itertools import combinations

import rules


class Stopped(Exception):
    """Raised by the check function when the search has to stop (stop, limit, timeout)."""


def search(cfg, schedule, check=None):
    """Generator: yields all valid schedules that start with the given prefix, one by one."""
    if len(schedule) == len(cfg.slots):
        yield list(schedule)  # a copy, because the schedule keeps changing
        return
    count = cfg.slots[len(schedule)][2]
    # combinations => the order of doctors in a shift does not matter, no schedule is found twice
    for people in combinations(cfg.names, count):
        if check:
            check()  # pause, stop and node counting – handled by the caller
        schedule.append(people)
        if is_valid(cfg, schedule):
            yield from search(cfg, schedule, check)
        schedule.pop()


def is_valid(cfg, schedule):
    """Do all the rules hold after the last slot was filled in?"""
    i = len(schedule) - 1
    if cfg.slots[i][1] == "N" and rules.shared(schedule[i], schedule[i - 1]):
        return False  # fixed rule: at most one shift a day (a 24h shift is not ethical)
    for rule in cfg.rules:
        if not rule.check(cfg, schedule):
            return False
    return True


def split(cfg, how_many):
    """Expands the tree breadth-first until it has at least `how_many` prefixes (tasks). Prefixes never overlap."""
    if len(missing_doctors(cfg)) > 0:
        return []  # a schedule provably does not exist, there is nothing to search
    tasks = [[]]
    while 0 < len(tasks) < how_many and len(tasks[0]) < len(cfg.slots):
        tasks = extend(cfg, tasks)
    return tasks  # for small inputs these may already be complete schedules – search just yields them


def extend(cfg, tasks):
    """Extends every prefix by one slot in all valid ways."""
    new = []
    for prefix in tasks:
        count = cfg.slots[len(prefix)][2]
        for people in combinations(cfg.names, count):
            if is_valid(cfg, prefix + [people]):
                new.append(prefix + [people])
    return new


def can_work(cfg, doctor, day, shift):
    """May the doctor work on the day and shift according to the 'cannot' rules?"""
    for rule in cfg.rules:
        if rule.forbids(doctor, day, shift):
            return False
    return True


def missing_doctors(cfg):
    """Quick check in advance: days when fewer doctors are available than needed."""
    problems = []
    for day in range(cfg.days):
        needed = cfg.slots[2 * day][2] + cfg.slots[2 * day + 1][2]
        available = []
        for x in cfg.names:
            if can_work(cfg, x, day, "D") or can_work(cfg, x, day, "N"):
                available.append(x)
        if len(available) < needed:
            problems.append((day, available, needed))
    return problems
