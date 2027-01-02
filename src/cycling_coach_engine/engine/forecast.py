"""Form forecast for event day: daily CTL/ATL/TSB from planned load.

Constants: `methodology.thresholds("forecast")` (42/7). Initial CTL/ATL come from the latest wellness record up
to today. Days without planned load use the assumption "load = CTL x phase factor". TSB of a day is "morning
form" (CTL - ATL at the end of the previous day).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, timedelta

from cycling_coach_engine import methodology
from cycling_coach_engine.domain.enums import Phase
from cycling_coach_engine.domain.models import Event
from cycling_coach_engine.engine import season
from cycling_coach_engine.engine.context import PlanningContext


@dataclass
class Point:
    day: date
    load: float
    ctl: float
    atl: float
    tsb: float  # morning form of the day: CTL - ATL at the end of the previous day
    assumed: bool = False  # the load of the day is an assumption, not a plan


@dataclass
class EventForecast:
    event: Event
    points: list[Point]
    corridor: tuple[float, float] | None
    tsb: float | None  # form on the morning of the event
    status: str  # in | below | above | no_corridor | no_data
    codes: list[str] = field(default_factory=list)


@dataclass
class Proposal:
    event: Event
    factor: float  # multiplier of planned load in the taper window
    window: tuple[date, date]
    tsb_before: float
    tsb_after: float
    loads: dict[date, float]
    text: str
    codes: list[str]


def _th() -> dict:
    return methodology.thresholds("forecast")


def corridor_for(e: Event) -> tuple[float, float] | None:
    c = _th().get("corridor", {}).get(e.priority.value)
    return (float(c[0]), float(c[1])) if c else None


def project(ctl0: float, atl0: float, loads: dict[date, float], start: date, end: date,
            assumed: set[date] | None = None) -> list[Point]:
    """CTL/ATL with exponential decay 1-exp(-1/tau). `start` is the first day after the date of the initial values."""
    th = _th()
    kc, ka = 1 - math.exp(-1 / th.get("ctl_days", 42)), 1 - math.exp(-1 / th.get("atl_days", 7))
    ctl, atl, out, d = ctl0, atl0, [], start
    while d <= end:
        load = loads.get(d, 0.0)
        out.append(Point(d, load, 0.0, 0.0, ctl - atl, d in (assumed or set())))
        ctl += (load - ctl) * kc
        atl += (load - atl) * ka
        out[-1].ctl, out[-1].atl = ctl, atl
        d += timedelta(days=1)
    return out


def _fallback(ctx: PlanningContext, day: date, ctl: float) -> float:
    sd = season.day_phase(ctx.events, day)
    phase = sd.phase or Phase.TRANSITION
    return ctl * _th().get("fallback_load_ratio", {}).get(phase.value, 1.0)


def loads_to(ctx: PlanningContext, start: date, end: date, ctl: float,
             planned: dict[date, float]) -> tuple[dict[date, float], set[date]]:
    loads, assumed = {}, set()
    d = start
    while d <= end:
        if d in planned:
            loads[d] = planned[d]
        else:
            loads[d] = _fallback(ctx, d, ctl)
            assumed.add(d)
        d += timedelta(days=1)
    return loads, assumed


def forecast_event(ctx: PlanningContext, e: Event, planned: dict[date, float]) -> EventForecast:
    w = ctx.morning_wellness()
    if w is None or w.ctl is None or w.atl is None:
        return EventForecast(e, [], corridor_for(e), None, "no_data", ["forecast_no_wellness"])
    start = w.date + timedelta(days=1)
    if e.date < start:
        return EventForecast(e, [], corridor_for(e), None, "no_data", ["event_in_past"])
    loads, assumed = loads_to(ctx, start, e.date, w.ctl, planned)
    pts = project(w.ctl, w.atl, loads, start, e.date, assumed)
    cor = corridor_for(e)
    tsb = pts[-1].tsb
    if cor is None:
        return EventForecast(e, pts, None, tsb, "no_corridor", [])
    status = "below" if tsb < cor[0] else "above" if tsb > cor[1] else "in"
    return EventForecast(e, pts, cor, tsb, status, [f"forecast_tsb_{status}"])


def propose(ctx: PlanningContext, fc: EventForecast, planned: dict[date, float]) -> Proposal | None:
    """Plan correction when the forecast is outside the corridor: scale the load in the taper window so TSB lands in
    the middle. A suggestion only; the caller decides whether to apply it."""
    if fc.status not in ("below", "above") or fc.corridor is None or not fc.points:
        return None
    e, w = fc.event, ctx.morning_wellness()
    first = max(fc.points[0].day, e.date - timedelta(days=max(season.taper_days(e), 7)))
    last = e.date - timedelta(days=1)
    if first > last:
        return None
    base, assumed = loads_to(ctx, fc.points[0].day, e.date, w.ctl, planned)
    target = sum(fc.corridor) / 2

    def tsb_at(f: float) -> tuple[float, dict[date, float]]:
        loads = {d: (v * f if first <= d <= last else v) for d, v in base.items()}
        return project(w.ctl, w.atl, loads, fc.points[0].day, e.date)[-1].tsb, loads

    lo, hi = 0.2, 1.8
    codes = [f"forecast_tsb_{fc.status}"]
    f_lo, f_hi = tsb_at(lo)[0], tsb_at(hi)[0]
    if not (f_hi <= target <= f_lo):
        f = lo if target > f_lo else hi
        codes.append("corridor_unreachable_by_taper_window")
    else:
        for _ in range(40):
            mid = (lo + hi) / 2
            if tsb_at(mid)[0] > target:
                lo = mid
            else:
                hi = mid
        f = (lo + hi) / 2
    after, loads = tsb_at(f)
    verb = "reduce" if f < 1 else "increase"
    text = (f"Form forecast for \"{e.name}\" ({e.date:%d.%m}): TSB {fc.tsb:+.0f}, corridor "
            f"{fc.corridor[0]:+.0f}...{fc.corridor[1]:+.0f}. Suggestion: {verb} load {first:%d.%m}-{last:%d.%m} "
            f"to {f:.0%} of the plan; the forecast becomes {after:+.0f}.")
    return Proposal(e, round(f, 2), (first, last), fc.tsb, after, loads, text, codes)
