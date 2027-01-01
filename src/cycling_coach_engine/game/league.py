"""Friends league: a week's table by points for the own plan. Only a name, points and the place leave this module."""

from __future__ import annotations

from collections.abc import Iterable

from cycling_coach_engine.game.plan import GameModel
from cycling_coach_engine.game.week import WeekResult

MIN_COVERAGE = 5 / 7  # game rule: fewer scored days than this and the week is not ranked
DEFIANCE_CODES = ("easing_ignored", "intensity_ban_ignored")


class LeagueRow(GameModel):
    """The whole public record. No reason is given for missing points."""

    place: int | None
    name: str
    points: int | None


def league_points(week: WeekResult) -> int | None:
    """Points of the finished days, at most 100 per day.

    - A planned rest day counts as much as the average training day of that week. Otherwise a rider who skips
      everything would live off rest days. Rest because of illness, injury or a red morning always counts in full.
    - Points lost by riding over an eased day, or hard when intensity was ruled out, are taken off twice.
    - Days without data, or with Strava data, are filled with the rider's own average.
    """
    closed = [d for d in week.days if not d.score.open]
    known = [(d, d.score.points) for d in closed if d.score.points is not None and d.score.shareable]
    if not known or len(known) < MIN_COVERAGE * len(closed):
        return None
    training = [points for d, points in known if d.target.sessions]
    rest_worth = sum(training) / len(training) / 100 if training else 1.0
    total = 0.0
    for d, points in known:
        total += points if d.target.sessions or d.target.protected else points * rest_worth
        if d.score.reason_codes[0] in DEFIANCE_CODES:
            total -= 100 - points
    return max(0, round(total * len(closed) / len(known)))


def league_table(entries: Iterable[tuple[str, int | None]]) -> tuple[LeagueRow, ...]:
    """Equal points share a place (1, 1, 3). Riders without points come last, without a place."""
    rows = sorted(entries, key=lambda e: (e[1] is None, -(e[1] or 0), e[0]))
    scores = [points for _, points in rows]
    return tuple(LeagueRow(place=None if points is None else scores.index(points) + 1, name=name, points=points)
                 for name, points in rows)
