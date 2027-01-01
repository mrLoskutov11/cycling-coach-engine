"""What the plan asked for: the week before any adaptation, and the target of each day after the morning decision.

The engine changes plans in place, so both are copied into frozen values. Take the baseline right after
`build_week` and the day target right after `adapt_day`, then store them: they cannot be rebuilt later.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date as Date

from pydantic import BaseModel, ConfigDict

from cycling_coach_engine.domain.enums import INTENSITY_TYPES, WorkoutType
from cycling_coach_engine.domain.models import DayPlan, PlannedWorkout, WeeklyPlan
from cycling_coach_engine.engine.daily import DailyDecision
from cycling_coach_engine.engine.recovery import RED

# Reason codes of the engine that lighten a day to protect the rider. Lack of time and weather are not here.
PROTECTIVE_CODES = frozenset({
    "red_flag_rest", "recovery_downgrade", "long_downgrade_red", "long_shortened_amber", "capped_by_health",
    "provoking_activity_removed", "recovery_remove_embedded_intensity", "assignment_health_restricted",
    "post_key_duration_cap", "weekly_intensity_budget_used", "memory_long_response_shorten",
    "load_response_shorten", "load_response_replace", "key_stimulus_done",
})
NO_INTENSITY_CODES = frozenset({
    "red_flag_rest", "recovery_downgrade", "long_downgrade_red", "recovery_remove_embedded_intensity",
    "assignment_health_restricted", "weekly_intensity_budget_used", "load_response_replace", "key_stimulus_done",
})
_HEALTH_FLAGS = ("illness_", "injury_", "return_")
_NOT_ASKED = ("missed", "replaced", "cancelled")
MIN_EASING_TSS = 10.0  # assumption: smaller cuts are below the noise of a ride's load


class GameModel(BaseModel):
    model_config = ConfigDict(frozen=True)


class PlannedSession(GameModel):
    id: str
    kind: WorkoutType
    name: str
    load: float
    is_key: bool = False


class BaselineDay(GameModel):
    date: Date
    sessions: tuple[PlannedSession, ...] = ()

    @property
    def load(self) -> float:
        return round(sum(s.load for s in self.sessions), 1)


class WeekBaseline(GameModel):
    """The week as it was first planned."""

    week_start: Date
    days: tuple[BaselineDay, ...]

    @property
    def load(self) -> float:
        return round(sum(d.load for d in self.days), 1)


class DayTarget(GameModel):
    """What the engine asked for on one day. Private: the flags and reason codes say something about health."""

    date: Date
    sessions: tuple[PlannedSession, ...] = ()
    load_before: float = 0.0  # the same day before it was eased
    eased: bool = False  # lightened to protect the rider
    protected: bool = False  # illness, injury or a red morning: doing less costs nothing
    intensity_allowed: bool = True
    moved_key: bool = False  # holds a key session moved from another day
    reason_codes: tuple[str, ...] = ()

    @property
    def load(self) -> float:
        return round(sum(s.load for s in self.sessions), 1)

    @property
    def key_load(self) -> float:
        return round(sum(s.load for s in self.sessions if s.is_key), 1)

    @property
    def has_intensity(self) -> bool:
        return any(s.kind in INTENSITY_TYPES for s in self.sessions)


def _asked(sessions: Iterable[PlannedWorkout]) -> list[PlannedWorkout]:
    return [s for s in sessions if s.status not in _NOT_ASKED and s.type != WorkoutType.REST]


def _session(s: PlannedWorkout) -> PlannedSession:
    return PlannedSession(id=s.id, kind=s.type, name=s.workout.name, load=s.load, is_key=s.is_key)


def _day(d: DayPlan) -> BaselineDay:
    return BaselineDay(date=d.date, sessions=tuple(_session(s) for s in _asked(d.sessions)))


def take_baseline(plan: WeeklyPlan) -> WeekBaseline:
    return WeekBaseline(week_start=plan.week_start, days=tuple(_day(d) for d in sorted(plan.days, key=lambda d: d.date)))


def rebase(baseline: WeekBaseline, plan: WeeklyPlan, from_date: Date) -> WeekBaseline:
    """The week was rebuilt with `build_week`: days before `from_date` keep their history, the rest is the new plan."""
    if plan.week_start != baseline.week_start:
        raise ValueError("the rebuilt plan belongs to another week")
    fresh = take_baseline(plan)
    return WeekBaseline(week_start=baseline.week_start,
                        days=(*(d for d in baseline.days if d.date < from_date),
                              *(d for d in fresh.days if d.date >= from_date)))


def _any(codes: Iterable[str], wanted: frozenset[str]) -> bool:
    return any(c in wanted or (c.startswith("memory_") and c.endswith("_poor")) for c in codes)


def day_target(before: DayPlan, decision: DailyDecision, *, baseline: WeekBaseline | None = None,
               replanned: Iterable[str] = ()) -> DayTarget:
    """Freeze the morning decision for `before`, the day as it stood when `adapt_day` was called.

    If `after_activity` had already lightened this day, pass its reason codes as `replanned` together with the
    baseline: the easing is then measured from the original day.
    """
    if before.date != decision.date:
        raise ValueError("the decision belongs to another day")
    replanned = tuple(replanned)
    original = _asked(before.sessions)
    load_before = sum((s.base_workout or s.workout).planned_load() for s in original)
    had_intensity = any((s.base_workout or s.workout).kind in INTENSITY_TYPES for s in original)
    if baseline is not None and _any(replanned, PROTECTIVE_CODES):
        first = next((d for d in baseline.days if d.date == before.date), None)
        if first is not None:
            load_before = max(load_before, first.load)
            had_intensity = had_intensity or any(s.kind in INTENSITY_TYPES for s in first.sessions)
    asked = _asked(decision.sessions)
    codes = tuple(dict.fromkeys((*replanned, *decision.reason_codes)))
    rec = decision.recovery
    target = DayTarget(
        date=before.date, sessions=tuple(_session(s) for s in asked), load_before=round(load_before, 1),
        protected=rec is not None and (rec.rest or rec.level == RED or any(f.startswith(_HEALTH_FLAGS) for f in rec.flags)),
        intensity_allowed=not (_any(codes, NO_INTENSITY_CODES)
                               or (rec is not None and (rec.rest or rec.no_intensity or rec.level == RED))),
        moved_key=any(s.is_key and s.moved_from is not None for s in asked), reason_codes=codes)
    lighter = target.load_before - target.load >= MIN_EASING_TSS or (had_intensity and not target.has_intensity)
    return target.model_copy(update={"eased": lighter and _any(codes, PROTECTIVE_CODES)})


def target_from_baseline(day: BaselineDay) -> DayTarget:
    """No morning decision was stored: the rider was last told the original plan."""
    return DayTarget(date=day.date, sessions=day.sessions, load_before=day.load, reason_codes=("target_from_plan",))
