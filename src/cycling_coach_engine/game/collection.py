"""Beaten bosses, achievements and the museum of unridden workouts. All of it is for the rider only.

Nothing here counts consecutive days, so a rest day cannot break anything.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import date as Date

from cycling_coach_engine.domain.enums import WorkoutType
from cycling_coach_engine.domain.models import DayPlan, PlannedWorkout
from cycling_coach_engine.game.plan import GameModel
from cycling_coach_engine.game.week import WeekResult

ON_TARGET_POINTS = 90  # game rule

# code: (title, what it is for, how many times it must happen)
ACHIEVEMENTS: dict[str, tuple[str, str, int]] = {
    "first_boss": ("First Blood", "beat a weekly boss", 1),
    "ten_bosses": ("Boss Collector", "beat ten weekly bosses", 10),
    "ten_rests": ("Master of the Sofa", "keep ten planned rest days", 10),
    "five_eased": ("Good Listener", "ride easier five times when the engine asks for it", 5),
    "second_chance": ("Second Chance", "complete a key session that was moved", 1),
    "on_target_week": ("Bullseye", "finish a whole week at 90 points or more every day", 1),
}


class Trophy(GameModel):
    week_start: Date
    boss: str
    health: float


class Achievement(GameModel):
    code: str
    title: str
    description: str
    earned_on: Date
    reason_code: str = "achievement_earned"


def _finished(weeks: Iterable[WeekResult]) -> list[WeekResult]:
    """Only finished weeks count: an open week may still change."""
    return sorted({w.week_start: w for w in weeks if w.final}.values(), key=lambda w: w.week_start)


def trophies(weeks: Iterable[WeekResult]) -> tuple[Trophy, ...]:
    return tuple(Trophy(week_start=w.week_start, boss=w.boss.name, health=w.boss.health)
                 for w in _finished(weeks) if w.boss.status == "beaten")


def achievements(weeks: Iterable[WeekResult]) -> tuple[Achievement, ...]:
    events: dict[str, list[Date]] = {code: [] for code in ACHIEVEMENTS}
    for week in _finished(weeks):
        last = week.days[-1].target.date
        if week.boss.status == "beaten":
            events["first_boss"].append(last)
            events["ten_bosses"].append(last)
        for d in week.days:
            if d.score.points == 100 and not d.target.sessions:
                events["ten_rests"].append(d.target.date)
            if d.score.points == 100 and d.target.eased:
                events["five_eased"].append(d.target.date)
            if d.target.moved_key and any(h.date == d.target.date and h.reason_code == "critical_hit" for h in week.boss.hits):
                events["second_chance"].append(d.target.date)
        if week.boss.full_health > 0 and all((d.score.points or 0) >= ON_TARGET_POINTS for d in week.days):
            events["on_target_week"].append(last)
    earned = [Achievement(code=code, title=title, description=text, earned_on=sorted(events[code])[need - 1])
              for code, (title, text, need) in ACHIEVEMENTS.items() if len(events[code]) >= need]
    return tuple(sorted(earned, key=lambda a: (a.earned_on, a.code)))


class Exhibit(GameModel):
    """A workout the engine took off the plan. Health data: show it to the rider only."""

    id: str
    date: Date
    workout: str
    kind: WorkoutType
    minutes: int
    replaced_by: str | None  # None: rest
    reason_codes: tuple[str, ...]
    explanation: tuple[str, ...] = ()


def exhibits(before: DayPlan, after: Sequence[PlannedWorkout], reason_codes: Iterable[str],
             explanation: Iterable[str] = ()) -> tuple[Exhibit, ...]:
    """Workouts of `before` that were cancelled or became another type. `after` is `DailyDecision.sessions` of that day,
    or the sessions of the day after `after_activity`."""
    now = {s.id: s for s in after if s.status not in ("replaced", "cancelled")}
    codes, lines = tuple(dict.fromkeys(reason_codes)), tuple(explanation)
    out = []
    for s in before.sessions:
        workout = s.base_workout or s.workout
        new = now.get(s.id)
        if s.status != "planned" or workout.kind == WorkoutType.REST or (new is not None and new.type == workout.kind):
            continue
        out.append(Exhibit(id=f"{before.date}:{s.id}", date=before.date, workout=workout.name, kind=workout.kind,
                           minutes=workout.duration_min, replaced_by=new.workout.name if new else None,
                           reason_codes=codes, explanation=lines))
    return tuple(out)


def museum(items: Iterable[Exhibit]) -> tuple[Exhibit, ...]:
    """The collection in date order; the same exhibit is shown once."""
    return tuple(sorted({e.id: e for e in items}.values(), key=lambda e: (e.date, e.id)))
