"""Inputs of the training engine. Plain data, no I/O."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, time, timedelta

from cycling_coach_engine.domain import models as m
from cycling_coach_engine.domain.enums import Slot, Venue
from cycling_coach_engine.domain.weather import Forecast
from cycling_coach_engine.domain.workout import Workout


@dataclass
class PlanningContext:
    today: date
    profile: m.AthleteProfile
    prefs: m.Preferences
    state: m.TrainingState
    ftp: float | None
    wellness: list[m.Wellness] = field(default_factory=list)  # ascending by date
    garmin: dict[date, m.GarminDay] = field(default_factory=dict)  # Garmin data by wake-up date
    variant_choices: dict[str, str] = field(default_factory=dict)  # external_id -> structure variant
    workout_overrides: dict[str, Workout] = field(default_factory=dict)  # external_id -> workout of a re-test
    activities: list[m.Activity] = field(default_factory=list)
    analyses: list[m.ActivityAnalysis] = field(default_factory=list)
    events: list[m.Event] = field(default_factory=list)
    availability: list[m.Availability] = field(default_factory=list)
    travel: list[m.TravelContext] = field(default_factory=list)
    injuries: list[m.InjuryEntry] = field(default_factory=list)
    health: list[m.HealthEntry] = field(default_factory=list)
    goals: list[m.Goal] = field(default_factory=list)
    insights: list[m.CoachInsight] = field(default_factory=list)
    strength: list[m.StrengthState] = field(default_factory=list)
    strength_history: list[m.StrengthSession] = field(default_factory=list)
    forecasts: dict[date, Forecast] = field(default_factory=dict)
    intervals_stale: bool = False

    # ---------- wellness ----------

    def ctl(self, on: date | None = None) -> float | None:
        on = min(on or self.today, self.today)
        w = next((w for w in reversed(self.wellness) if w.date <= on and w.ctl is not None), None)
        return w.ctl if w else None

    def form(self) -> float | None:
        """Latest form (CTL - ATL), for planning upcoming days."""
        w = next((w for w in reversed(self.wellness) if w.date <= self.today and w.form is not None), None)
        return w.form if w else None

    def morning_wellness(self) -> m.Wellness | None:
        """CTL/ATL on the morning of today's decision: end of yesterday (Coggan TSB). Today's record may already
        include the load planned for today; it is used only when there are no earlier records."""
        w = next((w for w in reversed(self.wellness) if w.date < self.today and w.form is not None), None)
        return w or next((w for w in reversed(self.wellness) if w.date <= self.today and w.form is not None), None)

    def morning_form(self) -> float | None:
        w = self.morning_wellness()
        return w.form if w else None

    def eftp_series(self, days: int = 28) -> list[tuple[date, float]]:
        start = self.today - timedelta(days=days)
        return [(w.date, w.eftp) for w in self.wellness if w.eftp and start <= w.date <= self.today]

    # ---------- activities ----------
    def activities_between(self, a: date, b: date) -> list[m.Activity]:
        return [x for x in self.activities if a <= x.date <= b]

    def known_day_total(self, day: date) -> float | None:
        """Historical Intervals total can cover missing individual loads, but never today's planned load."""
        if day >= self.today or self.intervals_stale:
            return None
        activities = [a for a in self.activities if a.date == day]
        if not activities or all(a.load is not None for a in activities):
            return None
        total = next((w.day_load for w in reversed(self.wellness) if w.date == day), None)
        known = sum(a.load for a in activities if a.load is not None)
        return total if total is not None and total > 0 and total >= known else None

    def load_between(self, a: date, b: date) -> float:
        activities = self.activities_between(a, b)
        days = {x.date for x in activities}
        return round(sum(self.known_day_total(d) if self.known_day_total(d) is not None else
                         sum(x.load or 0 for x in activities if x.date == d) for d in days), 1)

    # ---------- travel ----------
    def travel_on(self, d: date) -> m.TravelContext | None:
        act = [t for t in self.travel if t.meta.active_on(d)]
        return act[-1] if act else None

    # ---------- events ----------
    def upcoming_events(self) -> list[m.Event]:
        return sorted(
            (e for e in self.events if e.date >= self.today and e.status == "planned" and e.meta.status == "active"),
            key=lambda e: e.date,
        )

    def event_on(self, d: date) -> m.Event | None:
        return next((e for e in self.events if e.date == d and e.status == "planned" and e.meta.status == "active"),
                    None)


@dataclass
class DayAvailability:
    date: date
    windows: list[m.TimeWindow]
    working_day: bool
    tentative: bool
    unavailable: bool
    reasons: list[str] = field(default_factory=list)
    indoor_only: bool = False
    no_bike: bool = False

    @property
    def capacity_min(self) -> int:
        return 0 if self.unavailable else sum(w.max_min for w in self.windows)

    def best_window(self, slot_pref: list[Slot] | None = None) -> m.TimeWindow | None:
        if self.unavailable or not self.windows:
            return None
        if slot_pref:
            for s in slot_pref:
                for w in self.windows:
                    if w.slot == s:
                        return w
        return max(self.windows, key=lambda w: w.max_min)

    def window(self, slot: Slot) -> m.TimeWindow | None:
        return next((w for w in self.windows if w.slot == slot), None)


DEFAULT_TEMPLATE: dict[int, list[m.TimeWindow]] = {
    **{wd: [m.TimeWindow(slot=Slot.EVENING, start=time(18, 0), max_min=90, typical_min=60, venue=Venue.ANY)]
       for wd in range(5)},
    5: [m.TimeWindow(slot=Slot.DAY, start=time(9, 0), max_min=240, typical_min=180, venue=Venue.ANY)],
    6: [m.TimeWindow(slot=Slot.DAY, start=time(9, 0), max_min=240, typical_min=180, venue=Venue.ANY)],
}


def resolve_day(ctx: PlanningContext, d: date) -> DayAvailability:
    """Weekly template + date overrides + travel + pause + illness."""
    wd = d.weekday()
    tmpl = next(
        (a for a in ctx.availability if a.kind == "template" and a.weekday == wd and a.meta.status == "active"),
        None,
    )
    windows = list(tmpl.windows) if tmpl else list(DEFAULT_TEMPLATE.get(wd, []))
    working = tmpl.working_day if tmpl else wd < 5
    tentative = tmpl.tentative if tmpl else False
    unavailable = tmpl.unavailable if tmpl else False
    reasons: list[str] = []

    overrides = [a for a in ctx.availability if a.kind == "override" and a.date == d and a.meta.status == "active"]
    for o in overrides:  # the last one wins
        working = o.working_day
        tentative = False
        unavailable = o.unavailable
        windows = list(o.windows)
        reasons.append(f"override:{o.note or 'availability'}")

    dav = DayAvailability(d, windows, working, tentative, unavailable, reasons)

    if ctx.state.paused_until and d <= ctx.state.paused_until:
        dav.unavailable = True
        dav.windows = []
        dav.reasons.append("paused")

    tr = ctx.travel_on(d)
    if tr:
        dav.reasons.append(f"travel:{tr.place_label}")
        if not tr.bike_available:
            dav.no_bike = True
            if not tr.trainer_available:
                dav.unavailable = True
                dav.windows = []
            else:
                dav.indoor_only = True
    return dav
