# Author: Lukas Hess (hess@spsejecna.cz), SPSE Jecna – school project PV, 2026
"""Schedule rules. Each rule type is one small class.

A schedule is a list of slots in the order D1, N1, D2, N2, ...; a slot is a tuple of doctor names.
A rule is always checked right after the last slot of the schedule has been filled in.
"""
import json


class Rule:
    """Common base of all rules. Subclasses override the ok() method."""

    def __init__(self, data, cfg):
        self.who = set(name_list(data, "who", cfg) or cfg.names)  # no "who" = all doctors
        self.days = cfg.expand_days(data.get("days"))
        self.shifts = expand_shifts(data.get("shift"))
        self.description = json.dumps(data)

    def applies(self, day, shift):
        """Does the rule apply to this day and shift?"""
        return day in self.days and shift in self.shifts

    def affected(self, people):
        """Doctors from the shift that the rule applies to."""
        return [x for x in people if x in self.who]

    def check(self, cfg, schedule):
        """Is the schedule still fine after the last slot was filled in?"""
        day, shift, _ = cfg.slots[len(schedule) - 1]
        if not self.applies(day, shift):
            return True
        return self.ok(cfg, schedule, day, shift, schedule[-1])

    def ok(self, cfg, schedule, day, shift, people):
        return True

    def forbids(self, doctor, day, shift):
        """Does the rule forbid the doctor to work? (only Cannot overrides this)"""
        return False

    def points(self, cfg, schedule):
        """Points for fulfilled preferences. (only Preference overrides this)"""
        return 0


class Cannot(Rule):
    """Doctors in 'who' must not work on the given days and shifts."""

    def ok(self, cfg, schedule, day, shift, people):
        return len(self.affected(people)) == 0

    def forbids(self, doctor, day, shift):
        return doctor in self.who and self.applies(day, shift)


class NotTogether(Rule):
    """At most one of the doctors in 'who' in the same shift."""

    def __init__(self, data, cfg):
        super().__init__(data, cfg)
        if len(self.who) < 2:
            raise ValueError("'who' must contain at least 2 doctors.")

    def ok(self, cfg, schedule, day, shift, people):
        return len(self.affected(people)) <= 1


class OnlyWith(Rule):
    """A doctor in 'who' may only work together with someone from the 'with' list."""

    def __init__(self, data, cfg):
        super().__init__(data, cfg)
        self.partners = name_list(data, "with", cfg)
        if len(self.partners) == 0:
            raise ValueError("'with' is missing – who the doctor may work with.")

    def ok(self, cfg, schedule, day, shift, people):
        for x in self.affected(people):
            others = [y for y in people if y != x]
            if not shared(others, self.partners):
                return False
        return True


class Qualification(Rule):
    """At least 'count' doctors with the given qualification must be in the shift."""

    def __init__(self, data, cfg):
        super().__init__(data, cfg)
        self.count = read_count(data)
        self.qualification = data.get("qualification")
        if type(self.qualification) is not str:
            raise ValueError("'qualification' is missing (text).")

    def ok(self, cfg, schedule, day, shift, people):
        if len(people) == 0:
            return True  # a shift that is not staffed
        qualified = [x for x in people if self.qualification in cfg.doctors[x]]
        return len(qualified) >= self.count


class NoDayAfterNight(Rule):
    """After a night shift a doctor must not work the day shift the next day."""

    def ok(self, cfg, schedule, day, shift, people):
        if shift == "N" or day == 0:
            return True
        last_night = schedule[-2]  # the slot before a day shift is the night shift of the previous day
        return not shared(self.affected(people), last_night)


class MaxInARow(Rule):
    """At most 'count' working days in a row (with shift N = nights in a row)."""

    def __init__(self, data, cfg):
        super().__init__(data, cfg)
        self.count = read_count(data)

    def ok(self, cfg, schedule, day, shift, people):
        for x in self.affected(people):
            if days_in_a_row(schedule, day, x, self.shifts) > self.count:
                return False
        return True


class ShiftCount(Rule):
    """Common base for Max and Min: counts a doctor's shifts in a week or the whole plan."""

    def __init__(self, data, cfg):
        super().__init__(data, cfg)
        self.count = read_count(data)
        self.period = data.get("period", "all")
        if self.period not in ("week", "all"):
            raise ValueError("'period' must be 'week' or 'all'.")

    def period_days(self, cfg, day):
        """Days of the period the day belongs to (weeks are counted from the start of the plan)."""
        if self.period == "all":
            return range(cfg.days)
        start = day // 7 * 7
        return range(start, min(start + 7, cfg.days))

    def shifts_of(self, cfg, schedule, doctor, day):
        """How many shifts covered by the rule the doctor has in the period of the day."""
        count = 0
        for d in self.period_days(cfg, day):
            if d in self.days and works(schedule, d, doctor, self.shifts):
                count += 1
        return count


class Max(ShiftCount):
    """A doctor may have at most 'count' shifts in the period."""

    def ok(self, cfg, schedule, day, shift, people):
        for x in self.affected(people):
            if self.shifts_of(cfg, schedule, x, day) > self.count:
                return False
        return True


class Min(ShiftCount):
    """A doctor must have at least 'count' shifts in the period."""

    def check(self, cfg, schedule):
        # Checked in every step: the branch is dropped as soon as the minimum can no longer be reached.
        i = len(schedule) - 1
        day = cfg.slots[i][0]
        left = self.slots_left(cfg, day, i)
        for x in self.who:
            if self.shifts_of(cfg, schedule, x, day) + left < self.count:
                return False
        return True

    def slots_left(self, cfg, day, i):
        """How many slots covered by the rule are left in the period after slot i."""
        count = 0
        for d in self.period_days(cfg, day):
            for k, shift in enumerate("DN"):
                j = 2 * d + k
                if j > i and self.applies(d, shift) and cfg.slots[j][2] > 0:
                    count += 1
        return count


class Preference(Rule):
    """Soft rule: rules nothing out, only gives points to each solution."""

    def points(self, cfg, schedule):
        points = 0
        for i, people in enumerate(schedule):
            day, shift, _ = cfg.slots[i]
            if self.applies(day, shift):
                points += len(self.affected(people))
        return points


TYPES = {"cannot": Cannot, "not_together": NotTogether, "only_with": OnlyWith,
         "qualification": Qualification, "no_day_after_night": NoDayAfterNight,
         "max_in_a_row": MaxInARow, "max": Max, "min": Min, "preference": Preference}


KEYS = ["type", "who", "with", "days", "shift", "count", "period", "qualification", "note"]


def create(data, cfg):
    """Factory: creates an object of the right rule class according to the 'type' key."""
    check_keys(data, KEYS)
    if data.get("type") not in list(TYPES):
        raise ValueError(f"unknown type, allowed types: {', '.join(TYPES)}.")
    return TYPES[data["type"]](data, cfg)


def check_keys(data, allowed):
    """Checks that data is a JSON object with known keys only, so that a typo is not silently ignored."""
    if type(data) is not dict:
        raise ValueError(f"expected an object {{ ... }}, not {data!r}.")
    for key in data:
        if key not in allowed:
            raise ValueError(f"unknown key {key!r} (allowed: {', '.join(allowed)}).")


def expand_shifts(shift):
    """Turns 'D', 'N' or nothing (= both shifts) into a set of shifts."""
    if shift is None:
        return {"D", "N"}
    if shift not in ("D", "N"):
        raise ValueError(f"unknown shift {shift!r} (allowed: D = day, N = night).")
    return {shift}


def name_list(data, key, cfg):
    """Returns the list of names from a rule and checks that all the doctors exist."""
    names = data.get(key, [])
    if type(names) is not list:
        raise ValueError(f"'{key}' must be a list of names.")
    for name in names:
        if name not in cfg.names:
            raise ValueError(f"unknown doctor {name!r}.")
    return names


def read_count(data):
    count = data.get("count")
    if type(count) is not int or count < 0:
        raise ValueError("'count' is missing (whole number >= 0).")
    return count


def shared(group_a, group_b):
    """Is any doctor in both groups?"""
    for x in group_a:
        if x in group_b:
            return True
    return False


def works(schedule, day, doctor, shifts):
    """Does the doctor work on the day in one of the given shifts? (only filled-in slots count)"""
    for k, shift in enumerate("DN"):
        i = 2 * day + k
        if shift in shifts and i < len(schedule) and doctor in schedule[i]:
            return True
    return False


def days_in_a_row(schedule, day, doctor, shifts):
    """How many days in a row, up to the given day, the doctor works."""
    count = 0
    while day >= 0 and works(schedule, day, doctor, shifts):
        count += 1
        day -= 1
    return count
