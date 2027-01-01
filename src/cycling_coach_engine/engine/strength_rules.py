"""Strength as part of load: sRPE x min, limits relative to cycling, frequency by phase.

sRPE load is stored separately from cycling TSS and not mixed into CTL. The platform already counts strength
activities that arrive with a load, so they must not be added to CTL again. Thresholds: `thresholds.strength`."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from statistics import mean

from cycling_coach_engine import methodology
from cycling_coach_engine.domain.enums import Phase
from cycling_coach_engine.domain.models import Activity, StrengthSession

STRENGTH_TYPES = ("WeightTraining", "Workout")


def _th() -> dict:
    return methodology.thresholds("strength")


def session_rpe(s: StrengthSession) -> float | None:
    """Session RPE: stated as a number, otherwise from set RIR (10 - RIR), otherwise from the verbal rating."""
    if s.rpe is not None:
        return float(s.rpe)
    rirs = [x.rir for x in s.sets if x.rir is not None]
    if rirs:
        return max(1.0, 10 - mean(rirs))
    return _th().get("effort_rpe", {}).get(s.effort or "")


def srpe_load(rpe: float | None, minutes: float | None) -> float | None:
    return None if rpe is None or not minutes else round(rpe * minutes, 1)


def session_load(s: StrengthSession) -> float | None:
    return srpe_load(session_rpe(s), s.minutes or _th().get("default_minutes", 45))


def weekly_srpe(sessions: list[StrengthSession], start: date, end: date) -> float:
    return round(sum(s.load_srpe or 0 for s in sessions if start <= s.date <= end), 1)


def intervals_counts_strength(activities: list[Activity], today: date) -> bool | None:
    """Whether strength is already in platform load: True if strength activities arrive with load > 0; None if unknown."""
    since = today - timedelta(days=_th().get("counts_in_intervals_days", 90))
    rows = [a for a in activities if a.type in STRENGTH_TYPES and a.date >= since]
    return any((a.load or 0) > 0 for a in rows) if rows else None


def sessions_per_week(month: int, phase: Phase, days_to_a: int | None = None) -> int:
    """Frequency by phase: base/general and winter 2-3, build 1-2, peak and taper 1 maintenance or 0."""
    th = _th()
    winter = month in th.get("winter_months", [11, 12, 1, 2, 3])
    t = th.get("per_week", {})
    if phase == Phase.BASE:
        return t.get("base_winter", 3) if winter else t.get("base", 2)
    if phase == Phase.TRANSITION:
        return (t.get("transition_winter", 3) if winter else
                t.get("transition_shoulder", 2) if month in th.get("shoulder_months", [4, 10]) else t.get("transition", 0))
    if phase == Phase.BUILD:
        return t.get("build_winter", 2) if winter else t.get("build", 1)
    if phase == Phase.SPECIFIC:
        return t.get("peak", 1)
    if phase == Phase.TAPER:
        return t.get("taper_far", 1) if days_to_a is not None and days_to_a > th.get("taper_far_days", 7) else t.get("taper", 0)
    if phase == Phase.MAINTENANCE:
        return t.get("maintenance", 1)
    return t.get("recovery", 1)


def at(day: date, slot: str | None = None) -> datetime:
    """Session moment: slot to hour; unknown time means late (end of day), to count "24 h after" cautiously."""
    th = _th()
    hour = th.get("slot_hours", {}).get(slot or "", th.get("unknown_time_hour", 18))
    return datetime(day.year, day.month, day.day, int(hour))


def heavy_legs_recent(history: list[StrengthSession], when: datetime) -> StrengthSession | None:
    """Heavy legs in the no_intensity_after_heavy_legs_h hours before `when` (from history)."""
    h = _th().get("no_intensity_after_heavy_legs_h", 24)
    for s in history:
        if s.kind == "heavy_legs" and timedelta(0) <= when - at(s.date) <= timedelta(hours=h):  # time unknown: the boundary is closed too
            return s
    return None


def heavy_legs_allowed(day: date, slot: str | None, key_moments: list[datetime]) -> bool:
    """Heavy legs no closer than 48 h before a key session."""
    t = at(day, slot)
    h = timedelta(hours=_th().get("no_heavy_legs_before_key_h", 48))
    return all(not (timedelta(0) <= k - t < h) for k in key_moments)
