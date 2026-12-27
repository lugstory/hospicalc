# Author: Lukas Hess (hess@spsejecna.cz), SPSE Jecna – school project PV, 2026
"""Configuration: hospital, doctors, shift staffing, rules and computation settings."""
import copy
import json
import os

import rules

DAYS = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"]
MODES = ["all", "limit", "timeout"]
KEYS = ["days", "first_day", "processes", "mode", "n", "timeout", "save_max", "why_timeout",
        "doctors", "staffing", "rules", "note"]


class Config:
    """A checked configuration loaded from JSON."""

    @staticmethod
    def from_file(file):
        with open(file, encoding="utf-8") as f:
            return Config(json.load(f))

    def __init__(self, data):
        rules.check_keys(data, KEYS)
        self.days = whole_number(data, "days")
        self.processes = whole_number(data, "processes", os.cpu_count() or 2)
        self.n = whole_number(data, "n", 1)
        self.timeout = whole_number(data, "timeout", 60)
        self.save_max = whole_number(data, "save_max", 1000)
        self.why_timeout = whole_number(data, "why_timeout", 10)
        self.first_day = data.get("first_day", "Mo")
        if self.first_day not in DAYS:
            raise ValueError(f"'first_day' must be one of {DAYS}.")
        self.mode = data.get("mode", "all")
        if self.mode not in MODES:
            raise ValueError(f"'mode' must be one of {MODES}.")
        self.doctors = data.get("doctors")
        if type(self.doctors) is not dict or len(self.doctors) == 0:
            raise ValueError("'doctors' must be a non-empty object {\"name\": [qualifications, ...]}.")
        for name in self.doctors:
            read_list(self.doctors, name)
        self.names = sorted(self.doctors)
        self.slots = self.create_slots(read_list(data, "staffing"))
        self.rules = []
        for number, r in enumerate(read_list(data, "rules"), 1):
            try:
                rule = rules.create(r, self)
            except ValueError as e:
                raise ValueError(f"Rule {number} {r}: {e}")
            rule.description = f"{number} {rule.description}"
            self.rules.append(rule)

    def create_slots(self, staffing):
        """List of slots (day, shift, number of doctors) in the order D1, N1, D2, N2, ..."""
        counts = {}
        for s in staffing:
            rules.check_keys(s, ["shift", "count", "days", "note"])
            count = s.get("count")
            if type(count) is not int or not 0 <= count <= len(self.doctors):
                raise ValueError(f"Staffing {s}: 'count' must be 0..{len(self.doctors)} (number of doctors).")
            for day in self.expand_days(s.get("days")):
                for shift in rules.expand_shifts(s.get("shift")):
                    counts[day, shift] = count  # a later item overrides an earlier one
        if len(counts) == 0:
            raise ValueError("'staffing' is missing – how many doctors the day and night shifts need.")
        slots = []
        for day in range(self.days):
            for shift in "DN":
                slots.append((day, shift, counts.get((day, shift), 0)))
        return slots

    def day_name(self, day):
        """Short name of the weekday (Mo..Su) for a plan day numbered from 0."""
        return DAYS[(DAYS.index(self.first_day) + day) % 7]

    def expand_days(self, days):
        """Turns e.g. ["Mo", "weekend", 3] into a set of day numbers from 0. None = all days."""
        if days is None:
            return set(range(self.days))
        if type(days) is not list:
            raise ValueError(f"'days' must be a list, not {days!r}.")
        for x in days:
            if x not in DAYS + ["weekend", "weekday"] and not (type(x) is int and 1 <= x <= self.days):
                raise ValueError(f"unknown day {x!r} (allowed: 1..{self.days}, {', '.join(DAYS)}, weekend, weekday).")
        result = set()
        for day in range(self.days):
            for x in days:
                if self.day_matches(day, x):
                    result.add(day)
        return result

    def day_matches(self, day, x):
        """Does the plan day (from 0) match x? x is a day number from 1, Mo..Su, weekend or weekday."""
        name = self.day_name(day)
        if x == "weekend":
            return name in ("Sa", "Su")
        if x == "weekday":
            return name not in ("Sa", "Su")
        if x in DAYS:
            return name == x
        return x == day + 1  # the user numbers days from 1, the program from 0

    def without_rule(self, index):
        """A copy of the configuration without one rule (for the why command)."""
        copied = copy.copy(self)
        copied.rules = self.rules[:index] + self.rules[index + 1:]
        return copied


def read_list(data, key):
    """Returns the value of the key (or an empty list) and checks it is a list."""
    value = data.get(key, [])
    if type(value) is not list:
        raise ValueError(f"'{key}' must be a list [ ... ], not {value!r}.")
    return value


def whole_number(data, key, default=None):
    """Returns the value of the key (or the default) and checks it is a whole number of at least 1."""
    value = data.get(key, default)
    if type(value) is not int or value < 1:
        raise ValueError(f"'{key}' must be a whole number of at least 1.")
    return value
