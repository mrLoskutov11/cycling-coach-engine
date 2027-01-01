"""Durability of long rides: heart-rate to power drift (Pw:HR) across comparable long rides.

Only comparable rides are compared: outdoor with outdoor, trainer with trainer, duration +/-25 %, IF +/-0.05
(IF must be known for both). Metric quality: power and heart rate present, decoupling computed, pauses <=
MAX_PAUSE_SHARE of the time. Below MIN_COMPARABLE rides there is no conclusion, and the gap is reported.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from statistics import median

from cycling_coach_engine.domain.models import Activity
from cycling_coach_engine.engine.analysis import is_ride

MIN_LONG_S = 150 * 60
LOOKBACK_DAYS = 120
DURATION_TOL = 0.25
IF_TOL = 0.05
MIN_COMPARABLE = 3
MAX_PAUSE_SHARE = 0.15
STABLE_PP = 1.5  # a drift change below 1.5 pp is within noise


@dataclass
class Durability:
    latest: Activity | None
    comparable: list[Activity] = field(default_factory=list)  # previous comparable rides, excluding the latest
    trend: str | None = None  # better | worse | stable | None (no conclusion)
    delta_pp: float | None = None
    missing: list[str] = field(default_factory=list)


def _quality_issue(a: Activity) -> str | None:
    """Why the drift of this ride cannot be used; None means it can."""
    if not a.has_power or not a.has_hr or a.decoupling is None:
        return "no power, heart rate or drift"
    if a.intensity is None:
        return "intensity (IF) unknown"
    if a.elapsed_time_s and (a.elapsed_time_s - a.moving_time_s) > MAX_PAUSE_SHARE * a.elapsed_time_s:
        return "many stops"
    return None


def _eligible(a: Activity) -> bool:
    return is_ride(a) and a.moving_time_s >= MIN_LONG_S and _quality_issue(a) is None


def _comparable(a: Activity, ref: Activity) -> bool:
    if a.trainer != ref.trainer:
        return False
    if abs(a.moving_time_s - ref.moving_time_s) > DURATION_TOL * ref.moving_time_s:
        return False
    if a.intensity is None or ref.intensity is None:  # the unknown is not treated as comparable
        return False
    return abs(a.intensity - ref.intensity) <= IF_TOL


def assess(activities: list[Activity], today: date) -> Durability:
    recent = [a for a in activities if is_ride(a) and a.moving_time_s >= MIN_LONG_S
              and 0 <= (today - a.date).days <= LOOKBACK_DAYS]
    longs = sorted((a for a in recent if _eligible(a)), key=lambda a: a.date)
    rejected: dict[str, int] = {}
    for a in recent:
        if (why := _quality_issue(a)) is not None:
            rejected[why] = rejected.get(why, 0) + 1
    skipped = [f"{n} not counted: {why}" for why, n in rejected.items()]
    if not longs:
        return Durability(None, missing=["no long rides of 2.5 h or more with power, heart rate, drift and IF in the last 4 months",
                                         *skipped])
    latest = longs[-1]
    comp = [a for a in longs[:-1] if _comparable(a, latest)]
    out = Durability(latest, comp, missing=skipped)
    if len(comp) + 1 < MIN_COMPARABLE:
        other = len(longs) - 1 - len(comp)
        out.missing.insert(0, f"{len(comp) + 1} comparable long rides, at least {MIN_COMPARABLE} needed"
                           + (f"; {other} more not compared (different duration, intensity or trainer/outdoor)"
                              if other else ""))
        return out
    base = median(a.decoupling for a in comp)
    out.delta_pp = round(latest.decoupling - base, 1)
    out.trend = "stable" if abs(out.delta_pp) < STABLE_PP else "better" if out.delta_pp < 0 else "worse"
    return out


def text(d: Durability) -> str:
    if d.latest is None:
        return "Durability cannot be assessed yet: " + "; ".join(d.missing) + "."
    head = (f"Latest long ride {d.latest.date:%d.%m}: {d.latest.moving_time_s // 60} min, "
            f"heart-rate drift {d.latest.decoupling:.1f}%" + (" (guide value 5% or less)." if d.latest.decoupling > 5 else "."))
    if d.trend is None:
        return head + " No trend: " + "; ".join(d.missing) + "."
    word = {"better": "better", "worse": "worse", "stable": "unchanged"}[d.trend]
    dates = ", ".join(f"{a.date:%d.%m}" for a in d.comparable[-4:])
    return (head + f" Compared with the median of {len(d.comparable)} comparable rides ({dates}): {word}"
            + (f" ({d.delta_pp:+.1f} pp)" if d.trend != "stable" else " (difference below 1.5 pp)")
            + ". Checked: same environment (outdoor/trainer), duration +/-25 %, known IF +/-0.05, power and heart rate "
            "present, stops 15 % or less." + (" Left out: " + "; ".join(d.missing) + "." if d.missing else ""))
