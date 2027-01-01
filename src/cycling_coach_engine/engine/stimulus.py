"""Actual power stimulus is independent of a scheduled workout or its completion.

Activity is the durable ledger (one row per source ID); facts are derived again on
input enrichment. Weekly quotas count each ride once, spacing crosses week boundaries.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import date

from cycling_coach_engine import methodology
from cycling_coach_engine.domain.enums import INTENSITY_TYPES, Outcome, WorkoutType
from cycling_coach_engine.domain.models import Activity
from cycling_coach_engine.engine.analysis import is_ride
from cycling_coach_engine.engine.context import PlanningContext


@dataclass(frozen=True)
class StimulusPolicy:
    """Minutes in a training zone that make a ride a key session; `key_stimulus` thresholds."""

    sweet_spot_min: float = 20
    threshold_min: float = 15
    vo2max_min: float = 8
    # surges on hills are not a key session: efforts are needed, or a noticeable share of the ride
    vo2max_effort_s: float = 30
    steady_effort_s: float = 180
    vo2max_share: float = 0.08
    steady_share: float = 0.12
    threshold_work_pct: float = 0.94  # between the Sweet Spot (up to 93 %) and threshold (from 95 %) targets of the library

    @classmethod
    def load(cls) -> StimulusPolicy:
        known = cls.__dataclass_fields__
        return cls(**{k: v for k, v in methodology.thresholds("key_stimulus").items() if k in known})


def _efforts(a: Activity, vo2: bool, pol: StimulusPolicy) -> list[tuple[int, float]] | None:
    """Work intervals of the needed intensity: (seconds, fraction of FTP). None: no markup to judge by."""
    if not a.ftp_at_time:
        return None
    work = [(i.duration_s, i.avg_power / a.ftp_at_time) for i in a.intervals if i.is_work and i.avg_power]
    if not work:
        return None
    lo, hi, need = (1.05, 9.0, pol.vo2max_effort_s) if vo2 else (0.84, 1.05, pol.steady_effort_s)
    return [(s, p) for s, p in work if s >= need and lo <= p < hi]


def key_stimulus(a: Activity, pol: StimulusPolicy | None = None,
                 planned: WorkoutType | None = None) -> tuple[WorkoutType, int] | None:
    """Key stimulus actually received in a ride, from time in the canonical zones:
    Z5-Z6 -> VO2max, Z4 -> threshold, sweet-spot time -> Sweet Spot. Returns (type, minutes in zone).

    Zones are cumulative, hence two refinements. Surges: minutes count if they are work intervals or a noticeable
    share of the ride. Sweet Spot and threshold overlap (91-97 % FTP is both): mean interval power decides, then
    time above Sweet Spot, then `planned` (the assigned type); without these, Sweet Spot, so that threshold is not
    consumed without reason."""
    if not is_ride(a) or not a.has_power or a.provenance == "strava" or (a.source or "").upper() == "STRAVA":
        return None
    pol = pol or StimulusPolicy.load()
    zones = a.power_zone_secs
    if len(zones) not in (0, 7) or any(v < 0 for v in zones):
        return None  # unknown extra bands may overlap; never silently truncate an aggregate
    elapsed = max(a.elapsed_time_s, a.moving_time_s)
    if elapsed > 0 and (sum(zones) > elapsed + 7 or (a.sweet_spot_secs or 0) > elapsed + 1):
        return None
    z = zones or [0] * 7
    sweet = a.sweet_spot_secs or 0
    total = a.moving_time_s or sum(z)

    def sustained(secs: int, need_min: float, *, vo2: bool) -> bool:
        if secs < need_min * 60:
            return False
        efforts = _efforts(a, vo2, pol)
        if efforts is not None and sum(s for s, _ in efforts) >= need_min * 30:  # markup may be partial: half is enough
            return True
        if vo2 and planned == WorkoutType.VO2MAX:
            return True  # 30/15 efforts are merged by the platform into one interval below 105 %
        return efforts is None and secs >= (pol.vo2max_share if vo2 else pol.steady_share) * total

    vo2_secs = z[4] + z[5]
    if sustained(vo2_secs, pol.vo2max_min, vo2=True):
        return WorkoutType.VO2MAX, round(vo2_secs / 60)
    thr = sustained(z[3], pol.threshold_min, vo2=False)
    sst = sustained(sweet, pol.sweet_spot_min, vo2=False)
    if thr and sst:
        steady = _efforts(a, False, pol)
        if steady:
            mean = sum(s * p for s, p in steady) / sum(s for s, _ in steady)
            thr = mean >= pol.threshold_work_pct
        elif z[3] - sweet < pol.threshold_min * 60:
            thr = planned == WorkoutType.THRESHOLD
    if thr:
        return WorkoutType.THRESHOLD, round(z[3] / 60)
    return (WorkoutType.SWEET_SPOT, round(sweet / 60)) if sst else None


def actual_keys(ctx: PlanningContext) -> dict[str, tuple[date, WorkoutType]]:
    """At most one weekly key credit per activity; physical stimulus wins over assignment."""
    assigned = {an.id: an.planned_type for an in ctx.analyses}
    out = {a.id: (a.date, f[0]) for a in ctx.activities
           if a.date <= ctx.today and (f := key_stimulus(a, planned=assigned.get(a.id)))}
    for an in ctx.analyses:
        if (an.id not in out and an.date <= ctx.today and an.planned_is_key
                and an.planned_type in INTENSITY_TYPES and an.outcome in (Outcome.COMPLETED, Outcome.PARTIAL)
                and not {"execution_unknown", "structure_not_followed"}.intersection(an.flags)):
            out[an.id] = (an.date, an.planned_type)
    return out


def awaiting_review(ctx: PlanningContext, s) -> bool:
    """There is already a ride that day that is not analysed yet: the session may be done, do not rewrite it."""
    from cycling_coach_engine.engine.analysis import is_commute, is_ride

    return s.status == "planned" and s.type.is_ride and any(
        a.date == s.date and not a.analyzed and not a.reconcile_pending and a.data_quality != "empty"
        and is_ride(a) and not is_commute(a, s) for a in ctx.activities)


def recovery_blocked(ctx: PlanningContext, on: date) -> bool:
    from cycling_coach_engine.engine.planning_policy import slow_recovery

    gap = 3 if slow_recovery(ctx) else 2  # same spacing as planned keys; calendar-day heuristic, not hours
    return any(0 <= (on - d).days < gap for d, _ in actual_keys(ctx).values())


def remaining_keys(ctx: PlanningContext, week_start: date, wanted: list[WorkoutType]) -> list[WorkoutType]:
    counts = Counter(k for d, k in actual_keys(ctx).values() if 0 <= (d - week_start).days < 7)
    slots = max(0, len(wanted) - sum(counts.values()))
    out = []
    for kind in wanted:
        if counts[kind]:
            counts[kind] -= 1
        else:
            out.append(kind)
    return out[:slots]
