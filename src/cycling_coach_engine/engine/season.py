"""Event calendar and season phases. Pure functions; thresholds: `methodology.thresholds("season")`.

Phases are counted back from the nearest A event: taper, peak, build, base. Between two close A events, when a
full cycle does not fit: a maintenance block with a short taper. B gets a short taper, C nothing.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

from cycling_coach_engine import methodology
from cycling_coach_engine.domain.enums import Phase, Priority
from cycling_coach_engine.domain.models import Event

DEFAULT_SPEED_KMH = {"gravel": 22, "road": 28, "any": 26}


@dataclass
class SeasonDay:
    phase: Phase | None  # None: no A events (goals decide)
    event: Event | None  # nearest A event (or the previous one while recovering)
    days_to_a: int | None
    codes: list[str] = field(default_factory=list)


def _active(events: list[Event], prio: Priority) -> list[Event]:
    return sorted((e for e in events if e.priority == prio and e.meta.status == "active" and e.status != "cancelled"),
                  key=lambda e: e.date)


def duration_h(e: Event) -> float | None:
    if e.duration_min:
        return e.duration_min / 60
    if e.distance_km:
        return e.distance_km / DEFAULT_SPEED_KMH.get(e.discipline.value, 26)
    return None


def kind(e: Event) -> str:
    """Event kind: ultra by duration, otherwise discipline (road/gravel/any)."""
    h = duration_h(e)
    if h is not None and h >= methodology.thresholds("season").get("ultra_min_duration_h", 8):
        return "ultra"
    return e.discipline.value


def taper_days(e: Event) -> int:
    th = methodology.thresholds("season")
    if e.priority == Priority.B:
        return int(th.get("taper_days_b", 4))
    if e.priority == Priority.C:
        return 0
    table = th.get("taper_days_a", {})
    return int(table.get(kind(e), table.get("any", 12)))


def taper_start(e: Event) -> date:
    """First day of the A-event taper: no later than Monday of the week before race week. The week is planned as a
    whole, so a weekend event would otherwise leave that week at full load."""
    return min(e.date - timedelta(days=taper_days(e)), e.date - timedelta(days=e.date.weekday() + 7))


def recovery_days(e: Event) -> int:
    """Recovery days after an event by priority and duration (table [[from_hours, days], ...])."""
    tiers = methodology.thresholds("season").get("recovery_days", {}).get(e.priority.value, [[0, 1]])
    h = duration_h(e) or 0.0
    days = tiers[0][1]
    for min_h, d in tiers:
        if h >= min_h:
            days = d
    return int(days)


def recovery_window(e: Event) -> tuple[date, date]:
    """Recovery days: from the day after the event through the last day, inclusive."""
    return e.date + timedelta(days=1), e.date + timedelta(days=recovery_days(e))


def in_b_taper(events: list[Event], day: date) -> Event | None:
    return next((b for b in _active(events, Priority.B)
                 if b.date >= day and (b.date - day).days <= taper_days(b)), None)


def in_recovery(events: list[Event], day: date) -> Event | None:
    """Event of any priority whose recovery window still includes `day` (the latest)."""
    hits = [e for p in Priority for e in _active(events, p) if e.date < day and recovery_window(e)[0] <= day <= recovery_window(e)[1]]
    return max(hits, key=lambda e: e.date) if hits else None


def after_a_race(events: list[Event], day: date) -> bool:
    """Day inside recovery after an A event. The week phase is set on Monday, so an event early in the week leaves it
    in "taper" and without this check a key session could follow 3 days after the event."""
    return in_recovery([e for e in events if e.priority == Priority.A], day) is not None


def before_start(events: list[Event], day: date) -> bool:
    """Last two days before an A or B event, across week boundaries: no hard or long sessions."""
    return any(0 < (e.date - day).days <= 2 for p in (Priority.A, Priority.B) for e in _active(events, p))


def day_phase(events: list[Event], day: date) -> SeasonDay:
    th = methodology.thresholds("season")
    a_events = _active(events, Priority.A)
    prev = max((e for e in a_events if e.date < day), key=lambda e: e.date, default=None)
    nxt = next((e for e in a_events if e.date >= day), None)
    if prev and day <= recovery_window(prev)[1]:
        return SeasonDay(Phase.RECOVERY, prev, (nxt.date - day).days if nxt else None, ["post_a_race_recovery"])
    if not nxt:
        return SeasonDay(None, None, None)
    days = (nxt.date - day).days
    codes = [f"a_event_in_{days}d"]
    taper = taper_days(nxt)
    if prev and (nxt.date - prev.date).days < th.get("full_cycle_days", 63):
        short = int(th.get("short_taper_days", 5))
        codes.append("close_a_events")
        if days <= short:
            return SeasonDay(Phase.TAPER, nxt, days, codes + ["short_taper"])
        return SeasonDay(Phase.MAINTENANCE, nxt, days, codes + ["maintenance_between_a"])
    if day >= taper_start(nxt):
        return SeasonDay(Phase.TAPER, nxt, days, codes)
    if days <= taper + th.get("peak_days", 21):
        return SeasonDay(Phase.SPECIFIC, nxt, days, codes + ["peak"])
    if days <= taper + th.get("peak_days", 21) + th.get("build_days", 49):
        return SeasonDay(Phase.BUILD, nxt, days, codes)
    return SeasonDay(Phase.BASE, nxt, days, codes)
