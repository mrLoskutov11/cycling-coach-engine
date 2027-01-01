"""What was done: one day's activities reduced to a load, without duplicates."""

from __future__ import annotations

import math
from collections.abc import Iterable
from datetime import date as Date
from datetime import timedelta

from cycling_coach_engine.domain.enums import Outcome, WorkoutType
from cycling_coach_engine.domain.models import Activity, ActivityAnalysis
from cycling_coach_engine.domain.workout import Workout
from cycling_coach_engine.engine.adjust import LoadPolicy
from cycling_coach_engine.engine.analysis import is_ride
from cycling_coach_engine.engine.stimulus import key_stimulus
from cycling_coach_engine.game.plan import DayTarget, GameModel

STRENGTH_TYPES = ("WeightTraining", "Workout")
HARD_RIDE_MIN_S = 20 * 60  # assumption: shorter rides with a high average are not a hard day


class DayActual(GameModel):
    date: Date
    load: float = 0.0
    key_done: bool | None = None  # None: no analysis, judge by load
    hard: bool = False
    complete: bool = True  # False: a ride is there but its load is unknown
    shareable: bool = True  # False: uses Strava data, which may be shown to its owner only
    activity_ids: tuple[str, ...] = ()
    reason_codes: tuple[str, ...] = ()


def is_strava(a: Activity) -> bool:
    return a.provenance == "strava" or (a.source or "").upper() == "STRAVA"


def _group(a: Activity) -> str:
    return "ride" if is_ride(a) else "strength" if a.type in STRENGTH_TYPES else a.type


def _same(a: Activity, b: Activity) -> bool:
    """One workout recorded twice, for example by a watch and a bike computer."""
    if a.id == b.id:
        return True
    if _group(a) != _group(b):
        return False
    if a.start_time and b.start_time:
        a0, b0 = a.start_time.replace(tzinfo=None), b.start_time.replace(tzinfo=None)
        a_s, b_s = (max(x.elapsed_time_s, x.moving_time_s) for x in (a, b))
        shared = (min(a0 + timedelta(seconds=a_s), b0 + timedelta(seconds=b_s)) - max(a0, b0)).total_seconds()
        return shared > 0 and shared >= 0.5 * min(a_s, b_s)
    return a.moving_time_s > 0 and (a.moving_time_s, a.load) == (b.moving_time_s, b.load)


def unique(activities: Iterable[Activity]) -> list[Activity]:
    """Best record of every workout; the input order does not matter."""
    best_first = sorted(activities, key=lambda a: (is_strava(a), a.data_quality == "empty", a.load is None,
                                                   not a.has_power, -a.moving_time_s, a.id))
    out: list[Activity] = []
    for a in best_first:
        if not any(_same(a, kept) for kept in out):
            out.append(a)
    if any(a.derived_from != "wellness_day_load" for a in out):  # a day total would count the same rides again
        out = [a for a in out if a.derived_from != "wellness_day_load"]
    return sorted(out, key=lambda a: a.id)


def _strength_load(a: Activity, target: DayTarget) -> float:
    """Nominal load per hour, as in the plan: gym recordings have no power and their own load is not comparable."""
    seconds = max(a.moving_time_s, a.elapsed_time_s)
    if not seconds:
        return sum(s.load for s in target.sessions if s.kind == WorkoutType.STRENGTH)
    return Workout(name="", kind=WorkoutType.STRENGTH, planned_duration_s=seconds).planned_load()


def _load(a: Activity) -> float | None:
    if a.data_quality != "empty":
        if a.load is not None and math.isfinite(a.load) and a.load >= 0:
            return a.load
        if a.intensity and math.isfinite(a.intensity) and a.moving_time_s:
            return a.moving_time_s / 3600 * a.intensity**2 * 100
    return None


def day_actual(target: DayTarget, activities: Iterable[Activity],
               analyses: Iterable[ActivityAnalysis] = ()) -> DayActual:
    todays = unique(a for a in activities if a.date == target.date)
    ids = {a.id for a in todays}
    reviews = {an.id: an for an in analyses if an.id in ids}
    load, complete, codes = 0.0, True, []
    for a in todays:
        if a.type in STRENGTH_TYPES:
            load += _strength_load(a, target)
            codes.append("strength_nominal_load")
        elif (known := _load(a)) is not None:
            load += known
        elif is_ride(a):
            complete = False
            codes.append("ride_load_unknown")
    rides = [a for a in todays if is_ride(a)]
    key_done: bool | None = None
    if any(an.planned_is_key and an.outcome == Outcome.COMPLETED for an in reviews.values()):
        key_done = True
    elif rides and all(a.id in reviews and reviews[a.id].outcome != Outcome.UNVERIFIED for a in rides):
        key_done = False
    hard_if = LoadPolicy.load().hard_if
    hard = any(key_stimulus(a) is not None or ((a.intensity or 0) >= hard_if and a.moving_time_s >= HARD_RIDE_MIN_S)
               for a in rides)
    return DayActual(date=target.date, load=round(load, 1), key_done=key_done, hard=hard, complete=complete,
                     shareable=not any(is_strava(a) for a in todays), activity_ids=tuple(a.id for a in todays),
                     reason_codes=tuple(dict.fromkeys(codes)))
