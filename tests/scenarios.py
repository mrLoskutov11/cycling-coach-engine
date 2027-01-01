"""Synthetic athlete scenarios. Everything here is generated from a seed; no real data.

`run(pkg, seed)` builds inputs with the models of package `pkg`, runs the engine and returns a language-neutral
view of the results (numbers, enums, reason codes), used by the regression tests.
"""

from __future__ import annotations

import dataclasses
import importlib
import random
from datetime import date, datetime, time, timedelta
from enum import Enum
from typing import Any

from pydantic import BaseModel

TEXT_KEYS = {"id", "created_at", "fetched_at", "name", "objective", "notes", "text", "reason", "explanation",
             "statement", "note", "changes", "message", "summary_lines", "title", "sources", "basis",
             "block_objective", "verdict", "planned_id"}


def neutral(value: Any) -> Any:
    """Drop free text and random ids so results do not depend on wording or language."""
    if isinstance(value, BaseModel):
        value = value.model_dump()
    elif dataclasses.is_dataclass(value) and not isinstance(value, type):
        value = {f.name: getattr(value, f.name) for f in dataclasses.fields(value)}
    if isinstance(value, dict):
        if "parts" in value:  # (part title, planned min, recorded min)
            value = {**value, "parts": [list(p)[1:] for p in value["parts"]]}
        return {str(neutral(k)): neutral(v) for k, v in value.items() if k not in TEXT_KEYS}
    if isinstance(value, (set, frozenset)):
        return sorted(neutral(v) for v in value)
    if isinstance(value, (list, tuple)):
        return [neutral(v) for v in value]
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, (date, datetime, time)):
        return value.isoformat()
    if isinstance(value, float):
        return round(value, 6)
    if isinstance(value, str) and (" " in value or not value.isascii()):
        return "<text>"
    return value


class Engine:
    def __init__(self, pkg: str) -> None:
        def load(name: str) -> Any:
            return importlib.import_module(f"{pkg}.{name}")

        self.m = load("domain.models")
        self.e = load("domain.enums")
        for name in ("context", "weekly", "daily", "adjust", "analysis", "execution", "recovery", "forecast",
                     "cpw", "durability"):
            setattr(self, name, load(f"engine.{name}"))


def build_context(g: Engine, rnd: random.Random):
    m, e = g.m, g.e
    today = date(2031, 1, 6) + timedelta(days=rnd.randrange(0, 360))
    ftp = rnd.choice([None, 180.0, 250.0, 310.0])
    history = rnd.choice([0, 10, 60])
    ctl = rnd.choice([None, 15.0, 45.0, 85.0])
    wellness = []
    for back in range(min(history, 40), -1, -1):
        d = today - timedelta(days=back)
        low = back < 3 and rnd.random() < 0.25
        wellness.append(m.Wellness(
            id=d.isoformat(), date=d, ctl=ctl, atl=None if ctl is None else ctl + rnd.choice([-8, 0, 12, 35]),
            hrv=rnd.choice([None, 38.0 if low else 65.0 + rnd.randrange(-4, 5)]),
            resting_hr=rnd.choice([None, 60.0 if low else 50.0]),
            sleep_secs=rnd.choice([None, 4 * 3600 if low else 7 * 3600]),
            eftp=None if ftp is None else ftp * rnd.choice([1.0, 1.06, 0.93])))
    activities = []
    for back in range(history, 0, -1):
        if rnd.random() < 0.45:
            continue
        d = today - timedelta(days=back)
        minutes = rnd.choice([30, 60, 90, 180, 300])
        intensity = rnd.choice([0.55, 0.68, 0.8, 0.92])
        has_power = rnd.random() < 0.8
        zones = [600, minutes * 30, 300, rnd.choice([0, 1200]), rnd.choice([0, 600]), 0, 0] if has_power else []
        activities.append(m.Activity(
            id=f"a{back}", date=d, moving_time_s=minutes * 60, load=rnd.choice([None, minutes * intensity**2 * 1.7]),
            intensity=intensity if has_power else None, np=200 if has_power else None, has_power=has_power,
            has_hr=True, avg_hr=135, decoupling=rnd.choice([None, 2.5, 7.0]), power_zone_secs=zones,
            trainer=rnd.random() < 0.3))
    availability = []
    for wd in range(7):
        weekend = wd >= 5
        windows = [m.TimeWindow(slot=e.Slot.DAY if weekend else e.Slot.EVENING, start=time(9 if weekend else 18),
                                max_min=rnd.choice([240, 360] if weekend else [45, 90, 120]),
                                typical_min=rnd.choice([60, 90]))]
        availability.append(m.Availability(id=f"t{wd}", kind="template", weekday=wd, windows=windows,
                                           working_day=not weekend, unavailable=rnd.random() < 0.08))
    events = []
    if rnd.random() < 0.5:
        events.append(m.Event(id="race", name="Synthetic Race", date=today + timedelta(days=rnd.randrange(3, 90)),
                              priority=e.Priority(rnd.choice(["A", "B"])), distance_km=rnd.choice([None, 100.0, 300.0])))
    health = []
    if rnd.random() < 0.15:
        health.append(m.HealthEntry(id="h", date=today - timedelta(days=rnd.randrange(0, 3)), kind="illness",
                                    fever=rnd.choice([True, False, None])))
    injuries = []
    if rnd.random() < 0.12:
        injuries.append(m.InjuryEntry(id="i", start_date=today, body_area="knee", severity=rnd.choice([None, 2, 5, 8])))
    prefs = m.Preferences(training_plan_type=rnd.choice(list(e.TrainingPlanType)), weekend_long_min=(150, 300),
                          min_rest_days_per_week=rnd.choice([1, 2]))
    ctx = g.context.PlanningContext(
        today=today, profile=m.AthleteProfile(), prefs=prefs,
        state=m.TrainingState(phase=rnd.choice(list(e.Phase)), block_start=today - timedelta(days=14)),
        ftp=ftp, wellness=wellness, activities=activities, availability=availability, events=events,
        health=health, injuries=injuries)
    return ctx


def power_stream(g: Engine, workout, ftp: float, rnd: random.Random):
    """A noisy recording of the workout: on target, under target, cut short or with a stop."""
    factor = rnd.choice([1.0, 0.99, 0.85, 0.6])
    times, watts, t = [], [], 0
    for step in workout.flat_steps():
        for _ in range(step.duration_s):
            times.append(t)
            watts.append(round(step.mean_power * ftp * (factor if step.work else 1.0)) + rnd.randrange(-4, 5))
            t += 1
        if step.work and rnd.random() < 0.05:
            t += 45
    keep = int(len(times) * rnd.choice([1.0, 1.0, 0.6]))
    return g.execution.recorded_series(times[:keep], watts[:keep])


def run(pkg: str, seed: int) -> dict[str, Any]:
    g = Engine(pkg)
    rnd = random.Random(seed)
    ctx = build_context(g, rnd)
    week = g.weekly.week_start_of(ctx.today)
    built = g.weekly.build_week(ctx, week)
    plan = built.plan
    out: dict[str, Any] = {"week": neutral(built), "recovery": neutral(g.recovery.assess(ctx, ctx.today))}
    day = plan.day(ctx.today)
    out["daily"] = neutral(g.daily.adapt_day(ctx, day.model_copy(deep=True), plan=plan))

    sessions = [s for d in plan.days for s in d.sessions if s.workout.items]
    if sessions and ctx.ftp:
        session = rnd.choice(sessions)
        series = power_stream(g, session.workout, ctx.ftp, rnd)
        execution = g.execution.evaluate(session.workout, series, ctx.ftp)
        seconds = len(series.watts) if hasattr(series, "watts") else session.workout.duration_min * 60
        activity = g.m.Activity(
            id="done", date=session.date, moving_time_s=seconds, load=rnd.choice([None, 40.0, 150.0, 260.0]),
            intensity=rnd.choice([0.6, 0.85, 0.98]), has_power=True, has_hr=True, avg_hr=140, np=210)
        analysis = g.analysis.analyze(activity, session, ctx.ftp, execution)
        out["execution"] = neutral(execution)
        out["analysis"] = neutral(analysis)
        ctx.activities.append(activity)
        ctx.analyses.append(analysis)
        adjusted = plan.model_copy(deep=True)
        out["after_activity"] = neutral(g.adjust.after_activity(ctx, adjusted, activity, analysis, session))
        out["adjusted_plan"] = neutral(adjusted)
    missed = plan.model_copy(deep=True)
    out["missed"] = neutral(g.adjust.handle_missed(ctx, missed, week + timedelta(days=1), [], set()))
    out["missed_plan"] = neutral(missed)
    out["forecast"] = [neutral(g.forecast.forecast_event(ctx, ev, {d.date: d.load for d in plan.days}))
                       for ev in ctx.events]
    out["cpw"] = neutral(g.cpw.estimate(ctx.activities, ctx.today))
    out["durability"] = neutral(g.durability.assess(ctx.activities, ctx.today))
    return out
