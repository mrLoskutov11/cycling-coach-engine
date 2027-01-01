"""Crowns for a sprint, 5 and 20 minutes, by percent of the rider's own earlier best."""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from datetime import date as Date
from enum import StrEnum

from pydantic import field_validator

from cycling_coach_engine.game.plan import GameModel


class CrownKind(StrEnum):
    SPRINT = "sprint"
    FIVE_MINUTES = "five_minutes"
    TWENTY_MINUTES = "twenty_minutes"


DURATION_S = {CrownKind.SPRINT: 10, CrownKind.FIVE_MINUTES: 300, CrownKind.TWENTY_MINUTES: 1200}


class RideEfforts(GameModel):
    """Best average power of one ride per duration: {seconds: watts}. `Activity` does not carry these; never fill
    them from the average power of the ride."""

    activity_id: str
    date: Date
    efforts: dict[int, float]
    intensity_allowed: bool = True  # DayTarget.intensity_allowed of that day
    shareable: bool = True  # False for Strava data

    @field_validator("efforts")
    @classmethod
    def _real_efforts(cls, value: dict[int, float]) -> dict[int, float]:
        return {s: w for s, w in sorted(value.items()) if s > 0 and math.isfinite(w) and w > 0}


class CrownAttempt(GameModel):
    """One ride against the rider's own record. Private: a closed day may mean illness."""

    kind: CrownKind
    activity_id: str
    date: Date
    percent: float | None
    reason_code: str


class Crown(GameModel):
    """Public. An empty `holders` says nothing about why."""

    kind: CrownKind
    holders: tuple[str, ...]
    percent: float | None
    reason_code: str


def crown_attempts(rides: Iterable[RideEfforts], start: Date, end: Date) -> tuple[CrownAttempt, ...]:
    """Attempts from `start` to `end` inclusive. The record is the best of earlier days, so a second recording of the
    same ride cannot beat it and a recalculation gives the same answer."""
    history = sorted({r.activity_id: r for r in sorted(rides, key=lambda r: r.date)}.values(),
                     key=lambda r: (r.date, r.activity_id))
    out = []
    for ride in history:
        if not start <= ride.date <= end:
            continue
        for kind, seconds in DURATION_S.items():
            watts = ride.efforts.get(seconds)
            record = max((r.efforts[seconds] for r in history if r.date < ride.date and seconds in r.efforts), default=None)
            percent = None
            if watts is None:
                code = "no_data"
            elif not ride.intensity_allowed:
                code = "crowns_closed"
            elif record is None:
                code = "no_earlier_record"
            else:
                percent, code = round(100 * watts / record, 1), "crown_attempt"
            out.append(CrownAttempt(kind=kind, activity_id=ride.activity_id, date=ride.date, percent=percent, reason_code=code))
    return tuple(out)


def award_crowns(riders: Mapping[str, Iterable[RideEfforts]], start: Date, end: Date) -> tuple[Crown, ...]:
    """Equal percents share a crown. Rides that may not be shown to friends are left out."""
    best: dict[CrownKind, dict[str, float]] = {kind: {} for kind in CrownKind}
    for name, rides in riders.items():
        for a in crown_attempts([r for r in rides if r.shareable], start, end):
            if a.percent is not None:
                best[a.kind][name] = max(a.percent, best[a.kind].get(name, 0))
    out = []
    for kind, percents in best.items():
        top = max(percents.values(), default=None)
        out.append(Crown(kind=kind, percent=top, holders=tuple(sorted(n for n, p in percents.items() if p == top)),
                         reason_code="crown_vacant" if top is None else "crown_won"))
    return tuple(out)
