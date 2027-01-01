"""Points of a day, 0-100: how well it matched the rider's own plan. More than planned is never worth more.

All limits below are game rules chosen by the project, not physiology.
"""

from __future__ import annotations

from datetime import date as Date

from cycling_coach_engine.game.plan import MIN_EASING_TSS, DayTarget, GameModel
from cycling_coach_engine.game.rides import DayActual

FULL_FROM = 0.85  # share of the target load that already earns the full day
SPARE_SHARE, SPARE_TSS = 0.15, 10.0  # harmless excess: the larger of the two
FADE_SHARE, FADE_TSS = 0.75, 50.0  # excess beyond the spare that brings the day to zero
KEY_NOT_DONE_CAP = 80  # right load, wrong workout


class DayScore(GameModel):
    """Private: reason codes may reveal an eased or protected day. Share only league rows."""

    date: Date
    points: int | None  # None: not scored
    reason_codes: tuple[str, ...]
    open: bool = False  # the day is not over
    shareable: bool = True


def _over(target: DayTarget, load: float) -> float:
    """Share of the day kept after riding more than asked."""
    spare = max(SPARE_TSS, SPARE_SHARE * target.load)
    zero_at = target.load + spare + max(FADE_TSS, FADE_SHARE * target.load)
    if target.protected and not target.sessions:
        zero_at = target.load + spare  # told to rest because of illness, injury or a red morning
    elif target.eased and (cut := target.load_before - target.load) >= MIN_EASING_TSS:
        spare = min(spare, cut / 2)
        zero_at = min(zero_at, target.load_before)  # riding the original session is worth nothing
    limit = target.load + spare
    if load <= limit:
        return 1.0
    return max(0.0, 1 - (load - limit) / (zero_at - limit)) if zero_at > limit else 0.0


def ignored_ban(target: DayTarget, actual: DayActual) -> bool:
    return actual.hard and not target.intensity_allowed and not target.has_intensity


def score_day(target: DayTarget, actual: DayActual | None) -> DayScore:
    def result(points: int | None, *codes: str) -> DayScore:
        return DayScore(date=target.date, points=points, reason_codes=codes,
                        shareable=actual is None or actual.shareable)

    if actual is None or not actual.complete:
        return result(None, "no_data")
    if ignored_ban(target, actual):
        return result(0, "intensity_ban_ignored")
    kept = _over(target, actual.load)
    if kept < 1:
        return result(int(100 * kept), "easing_ignored" if target.eased or target.protected else "over_target")
    if target.protected:
        return result(100, "health_day_kept")
    if actual.load < FULL_FROM * target.load:
        return result(int(100 * actual.load / (FULL_FROM * target.load)), "under_target")
    if target.key_load and actual.key_done is False:
        return result(KEY_NOT_DONE_CAP, "key_not_completed")
    if target.eased:
        return result(100, "eased_day_kept")
    return result(100, "day_on_target" if target.sessions else "rest_kept")
