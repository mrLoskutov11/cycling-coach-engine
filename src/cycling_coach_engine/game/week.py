"""The week: daily points and the boss. Everything is recomputed from stored facts, so a late ride or a second
run never credits anything twice."""

from __future__ import annotations

from collections.abc import Collection, Iterable
from datetime import date as Date
from typing import Literal

from cycling_coach_engine.domain.models import Activity, ActivityAnalysis
from cycling_coach_engine.game.plan import DayTarget, GameModel, WeekBaseline, target_from_baseline
from cycling_coach_engine.game.rides import DayActual, day_actual
from cycling_coach_engine.game.score import FULL_FROM, DayScore, ignored_ban, score_day

CRIT_BONUS = 0.25  # game rule: a completed key session hits for a quarter more
MAX_BLOCKS = 1  # game rule: however many shields, they cover one missed easy day a week
MISSED_BELOW = 0.1  # game rule: under a tenth of the target the day counts as missed
BOSSES = ("Headwind Hydra", "The Gravel Golem", "Count Cobbles", "Crosswind Kraken", "Puncture Phantom",
          "The False Flat", "Baron von Bonk", "Hairpin Harpy", "The Sunday Sphinx", "Tarmac Troll")


class DayResult(GameModel):
    target: DayTarget
    actual: DayActual | None
    score: DayScore


class Hit(GameModel):
    date: Date
    damage: float
    reason_code: Literal["hit", "critical_hit"]


class Boss(GameModel):
    """`health` is what is left to do after the engine lightened the week; `damage` never exceeds it."""

    name: str
    full_health: float
    health: float
    damage: float
    hits: tuple[Hit, ...] = ()
    shields: int = 0  # earned by kept rest days
    blocked: tuple[Date, ...] = ()  # missed easy days a shield has covered
    status: Literal["no_boss", "fighting", "beaten", "stood_down", "escaped"]
    reason_codes: tuple[str, ...] = ()


class WeekResult(GameModel):
    week_start: Date
    days: tuple[DayResult, ...]  # past days and today
    boss: Boss
    final: bool  # the week is over


def _key_done(day: DayResult) -> bool:
    if day.actual is None or not day.target.key_load:
        return False
    if day.actual.key_done is not None:
        return day.actual.key_done
    return day.actual.load >= FULL_FROM * day.target.load


def _hit(day: DayResult) -> Hit | None:
    target, actual = day.target, day.actual
    if actual is None or not actual.complete or not actual.load or not target.load or ignored_ban(target, actual):
        return None
    damage = target.load * min(1.0, actual.load / (FULL_FROM * target.load))
    crit = _key_done(day)
    score = score_day(target, actual)
    if score.reason_codes == ("easing_ignored",):  # fades together with the points
        if not score.points:
            return None
        damage, crit = damage * score.points / 100, False
    return Hit(date=target.date, damage=round(damage + (CRIT_BONUS * target.key_load if crit else 0), 1),
               reason_code="critical_hit" if crit else "hit")


def _boss(baseline: WeekBaseline, days: tuple[DayResult, ...], final: bool) -> Boss:
    name = BOSSES[baseline.week_start.toordinal() // 7 % len(BOSSES)]
    full = baseline.load
    if full <= 0:
        return Boss(name=name, full_health=0, health=0, damage=0, status="no_boss", reason_codes=("nothing_planned",))
    asked = {d.target.date: d.target.load for d in days}
    health = min(full, sum(asked.get(d.date, d.load) for d in baseline.days))  # a moved session is not counted twice
    codes = ["boss_weakened_by_engine"] if health < full else []
    closed = [d for d in days if not d.score.open]
    shields = sum(not d.target.sessions and d.score.points == 100 for d in closed)
    missed: list[DayTarget] = []
    for d in closed:
        done = d.actual.load if d.actual and d.actual.complete else None
        if d.target.load <= 0:
            continue
        if done is None:  # unknown is not a miss
            health -= d.target.load
            codes.append("day_without_data")
        elif d.target.protected:
            health -= max(0.0, d.target.load - done)
        elif done < MISSED_BELOW * d.target.load and not d.target.key_load:
            missed.append(d.target)
    blocked = sorted(missed, key=lambda t: (-t.load, t.date))[:min(shields, MAX_BLOCKS)]
    health = max(0.0, round(health - sum(t.load for t in blocked), 1))
    if blocked:
        codes.append("shield_used")
    hits = tuple(h for d in days if (h := _hit(d)) is not None)
    dealt = sum(h.damage for h in hits)
    status: Literal["fighting", "beaten", "stood_down", "escaped"]
    if health < 1:
        status = "stood_down" if final else "fighting"
    elif dealt >= health - 0.5:  # rounding of daily loads
        status = "beaten"
    else:
        status = "escaped" if final else "fighting"
    return Boss(name=name, full_health=full, health=health, damage=round(min(dealt, health), 1), hits=hits, shields=shields,
                blocked=tuple(sorted(t.date for t in blocked)), status=status, reason_codes=(*dict.fromkeys(codes), f"boss_{status}"))


def play_week(baseline: WeekBaseline, targets: Iterable[DayTarget], activities: Iterable[Activity], *, today: Date,
              analyses: Iterable[ActivityAnalysis] = (), no_data: Collection[Date] = ()) -> WeekResult:
    """Score the days up to `today`. `no_data` lists days the application could not sync: they are not misses."""
    stored = {t.date: t for t in targets}
    activities, analyses = list(activities), list(analyses)
    days = []
    for planned in baseline.days:
        if planned.date > today:
            continue
        target = stored.get(planned.date) or target_from_baseline(planned)
        actual = None if planned.date in no_data else day_actual(target, activities, analyses)
        score = score_day(target, actual)
        if planned.date == today:
            score = score.model_copy(update={"points": None, "open": True, "reason_codes": ("day_open",)})
        days.append(DayResult(target=target, actual=actual, score=score))
    final = all(d.date < today for d in baseline.days)
    return WeekResult(week_start=baseline.week_start, days=tuple(days), boss=_boss(baseline, tuple(days), final), final=final)
