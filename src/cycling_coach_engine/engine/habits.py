"""Athlete habits from actual rides: on which weekdays they really ride.

Only observed data: share of weeks with a ride on that day. No conclusions about being "busy"; a habit only
changes the ORDER in which a key day is chosen, not load or constraints. Pure functions, no I/O.
"""
from __future__ import annotations

from datetime import date, timedelta
from statistics import median

from cycling_coach_engine.domain.enums import WorkoutType
from cycling_coach_engine.engine.analysis import is_ride
from cycling_coach_engine.engine.context import PlanningContext

WEEKS = 8  # observation window
MIN_ACTIVE_WEEKS = 5  # weeks without any ride (holiday, illness) are not counted as "not riding on Wednesdays"
MIN_RIDES = 12
MIN_MINUTES = 30  # shorter is a warm-up or commute, not training; rides without duration count by load
STEP = 0.125  # a share difference below one step (one week of eight) is no reason to reorder


def weekday_ride_rates(ctx: PlanningContext, week_start: date) -> dict[int, float] | None:
    """{weekday 0..6: share of active weeks in the window with a ride on it}; None if there is little data."""
    if ctx.intervals_stale:
        return None
    start = week_start - timedelta(weeks=WEEKS)
    rides = [a for a in ctx.activities if start <= a.date < week_start and is_ride(a)
             and (a.moving_time_s >= MIN_MINUTES * 60 or (a.load or 0) >= 20)]
    weeks = {(a.date - start).days // 7 for a in rides}
    if len(rides) < MIN_RIDES or len(weeks) < MIN_ACTIVE_WEEKS:
        return None
    days = {a.date for a in rides}
    return {wd: len({(d - start).days // 7 for d in days if d.weekday() == wd}) / len(weeks) for wd in range(7)}


def key_day_order(base: list[int], rates: dict[int, float] | None) -> list[int]:
    """Order for picking the key day: days the athlete rides more often first; ties keep the `base` order."""
    if not rates:
        return list(base)
    return sorted(base, key=lambda wd: (-round(rates[wd] / STEP), base.index(wd)))


INDOOR_MIN_RIDES = 5  # rides in the group of days needed to speak of a habit
INDOOR_HABIT = 0.8  # share of trainer rides above which weekdays without a stated venue count as trainer days


def indoor_share(ctx: PlanningContext, week_start: date) -> dict[str, float | None]:
    """Share of trainer rides over 8 weeks, separately for weekdays and weekends; None if little data."""
    out: dict[str, float | None] = {"weekday": None, "weekend": None}
    if ctx.intervals_stale:
        return out
    start = week_start - timedelta(weeks=WEEKS)
    rides = [a for a in ctx.activities if start <= a.date < week_start and is_ride(a)
             and (a.moving_time_s >= MIN_MINUTES * 60 or (a.load or 0) >= 20)]
    for name, group in (("weekday", [a for a in rides if a.date.weekday() < 5]),
                        ("weekend", [a for a in rides if a.date.weekday() >= 5])):
        if len(group) >= INDOOR_MIN_RIDES:
            out[name] = sum(1 for a in group if a.trainer or a.type == "VirtualRide") / len(group)
    return out


OVERSHOOT_MIN_N = 3
OVERSHOOT_MIN_TSS = 50  # median long-ride load overshoot over plan worth reporting


def long_overshoot(ctx: PlanningContext, week_start: date) -> tuple[int, float] | None:
    """(number of recent long rides, median TSS overshoot over plan) over 8 weeks; None if there is no pattern."""
    start = week_start - timedelta(weeks=WEEKS)
    deltas = [a.load_delta for a in ctx.analyses if a.planned_type == WorkoutType.LONG_RIDE
              and start <= a.date < week_start and a.load_delta is not None]
    if len(deltas) < OVERSHOOT_MIN_N or median(deltas) < OVERSHOOT_MIN_TSS:
        return None
    return len(deltas), float(median(deltas))
