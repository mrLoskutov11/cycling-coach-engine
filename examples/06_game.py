"""Scenario 6: one week of play, then eight simulated weeks of a friends league. Every rider here is invented."""

from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from datetime import date, timedelta

from synthetic import MONDAY, context

import cycling_coach_engine as cce
from cycling_coach_engine import game

BAD_MORNINGS = {1, 12, 22, 33, 43, 54}  # days of the simulation with low HRV and a high resting heart rate
Habit = Callable[[game.DayTarget, int], float]  # day target, day number -> share of the target that is ridden


def obeys(target: game.DayTarget, n: int) -> float:
    return 1.0


def ignores_easing(target: game.DayTarget, n: int) -> float:
    return target.load_before / target.load if target.eased and target.load else 1.0


def overdoes(target: game.DayTarget, n: int) -> float:
    return 1.6


def skips_half(target: game.DayTarget, n: int) -> float:
    return float(n % 2)


def weekend_only(target: game.DayTarget, n: int) -> float:
    return 1.5 if target.date.weekday() >= 5 else 0.0


@dataclass(frozen=True)
class Rider:
    name: str
    habit: Habit
    fitness: float = 55  # CTL at the start
    ftp: float = 250
    rest_day_tss: float = 0  # ridden on days that should be empty


RIDERS = (Rider("Ada (steady)", obeys), Rider("Bo (steady, half as fit)", obeys, fitness=28, ftp=160),
          Rider("Cy (ignores easing)", ignores_easing, rest_day_tss=-1), Rider("Di (skips half)", skips_half),
          Rider("Eli (overdoes)", overdoes, rest_day_tss=70), Rider("Flo (weekends only)", weekend_only))


def ride(day: date, load: float, n: int = 0, *, strength: bool = False) -> cce.Activity:
    """A steady recording that adds up to `load`."""
    seconds = round(load / (35 if strength else 50) * 3600)
    return cce.Activity(id=f"{day}-{n}", date=day, type="WeightTraining" if strength else "Ride", moving_time_s=seconds,
                        load=load, intensity=None if strength else 0.707, has_power=not strength, analyzed=True)


def recordings(rider: Rider, target: game.DayTarget, n: int) -> list[cce.Activity]:
    if not target.load:
        extra = rider.rest_day_tss if rider.rest_day_tss >= 0 else target.load_before  # -1: does the cancelled session
        return [ride(target.date, extra)] if extra else []
    share = rider.habit(target, n)
    return [ride(target.date, s.load * share, i, strength=s.kind == cce.WorkoutType.STRENGTH)
            for i, s in enumerate(target.sessions) if share]


def simulate(rider: Rider, weeks: int = 8) -> Iterator[tuple[game.WeekResult, float]]:
    """Each day: adapt, freeze the target, ride, replan. Yields every week with its actual TSS."""
    done: list[cce.Activity] = []
    fit = fat = rider.fitness
    state = cce.TrainingState()
    history: dict[date, tuple[float, float]] = {}
    for w in range(weeks):
        monday = MONDAY + timedelta(weeks=w)
        plan, baseline, targets = None, None, []
        for n in range(7 * w, 7 * w + 7):
            today = MONDAY + timedelta(days=n)
            history[today] = (fit, fat)
            bad = n in BAD_MORNINGS
            ctx = context(today, hrv_today=35 if bad else 65, resting_hr_today=62 if bad else 50)
            wellness = [x.model_copy(update=dict(zip(("ctl", "atl"), history.get(x.date, (rider.fitness,) * 2), strict=True)))
                        for x in ctx.wellness]
            before = [a.model_copy(update={"load": rider.fitness}) for a in ctx.activities if a.date < MONDAY]
            ctx = replace(ctx, ftp=rider.ftp, state=state, wellness=wellness, activities=[*before, *done])
            if plan is None or baseline is None:
                plan = cce.build_week(ctx, monday).plan
                baseline = game.take_baseline(plan)
            day = plan.day(today)
            assert day is not None
            target = game.day_target(day, cce.adapt_day(ctx, day, plan=plan), baseline=baseline)
            targets.append(target)
            new = recordings(rider, target, n)
            done += new
            for s in day.sessions:
                s.status = "done" if new else "planned"
            if not new and target.load:
                cce.handle_missed(ctx, plan, today, done, set())
            load = sum(a.load or 0 for a in new)
            fit, fat = fit + (load - fit) / 42, fat + (load - fat) / 7
        assert baseline is not None
        end = monday + timedelta(days=7)
        yield game.play_week(baseline, targets, done, today=end), sum(a.load or 0 for a in done if monday <= a.date < end)


def league(weeks: int = 8) -> dict[str, tuple[float, float]]:
    """Average weekly TSS and league points per rider."""
    out = {}
    for rider in RIDERS:
        played = list(simulate(rider, weeks))
        points = [game.league_points(week) or 0 for week, _ in played]
        out[rider.name] = (sum(tss for _, tss in played) / weeks, sum(points) / weeks)
    return out


def show_week(week: game.WeekResult) -> None:
    for d in week.days:
        asked = ", ".join(s.name for s in d.target.sessions) or "rest"
        ridden = d.actual.load if d.actual else 0
        print(f"  {d.target.date:%a}  asked {asked} ({d.target.load:.0f} TSS), did {ridden:.0f}: "
              f"{d.score.points} points  {', '.join(d.score.reason_codes)}")
    boss = week.boss
    print(f"  boss {boss.name}: {boss.status}, health {boss.full_health:.0f} -> {boss.health:.0f}, damage {boss.damage:.0f}, "
          f"critical hits {sum(h.reason_code == 'critical_hit' for h in boss.hits)}, shields {boss.shields}")


def main() -> dict:
    ada = list(simulate(RIDERS[0]))
    week = ada[0][0]
    print("1-2. Ada's first week: a bad Tuesday morning, and she listens")
    show_week(week)

    print("\n3. League of that week: names and points only")
    firsts = {r.name: next(simulate(r))[0] for r in RIDERS}
    table = game.league_table((name, game.league_points(w)) for name, w in firsts.items())
    for row in table:
        print(f"  {row.place or '-'}  {row.name:<25} {row.points}")

    saturday, sunday = MONDAY + timedelta(days=5), MONDAY + timedelta(days=6)
    past = MONDAY - timedelta(days=20)
    today_ride = game.RideEfforts(activity_id="ada-2", date=saturday, efforts={10: 760, 60: 430, 300: 312, 1200: 262, 2400: 240})
    crowns = game.award_crowns({
        "Ada": [game.RideEfforts(activity_id="ada-1", date=past, efforts={10: 800, 300: 320, 1200: 270}), today_ride],
        "Bo": [game.RideEfforts(activity_id="bo-1", date=past, efforts={10: 480, 300: 200}),
               game.RideEfforts(activity_id="bo-2", date=sunday, efforts={10: 470, 300: 206, 1200: 171})],
    }, MONDAY, sunday)
    print("\n4. Crowns, by percent of the own earlier best")
    for c in crowns:
        print(f"  {c.kind}: {', '.join(c.holders) or 'vacant'}" + (f" ({c.percent:g} %)" if c.percent else ""))

    weeks = [w for w, _ in ada]
    won = game.achievements(weeks)
    print("\n5. Ada's collection after eight weeks")
    print("  bosses:", ", ".join(t.boss for t in game.trophies(weeks)))
    for a in won:
        print(f"  {a.title}: {a.description} ({a.earned_on})")

    tuesday = MONDAY + timedelta(days=1)
    plan = cce.build_week(context(), MONDAY).plan
    day = plan.day(tuesday)
    assert day is not None
    decision = cce.adapt_day(context(tuesday, hrv_today=35, resting_hr_today=62), day, plan=plan)
    rooms = game.museum(game.exhibits(day, decision.sessions, decision.reason_codes, decision.explanation))
    print("\n6. Museum of unridden workouts (for Ada only)")
    for e in rooms:
        print(f"  {e.date}  {e.workout}, {e.minutes} min. Replaced by {e.replaced_by or 'rest'}: {', '.join(e.reason_codes)}")

    twin = game.pro_twin(today_ride, 64)
    print("\n7. Pro twin of the day")
    if twin.effort:
        print(f"  {twin.effort.rider}, {twin.effort.event}: {twin.effort.watts_per_kg} W/kg for {twin.effort.seconds} s "
              f"({twin.effort.evidence}); Ada {twin.watts_per_kg} W/kg for {twin.seconds} s, {twin.percent:g} %")
    pogacar = next(p for p in game.PRO_EFFORTS if p.rider == "Tadej Pogacar")
    print(f"  {game.held_line(today_ride, 64, pogacar)} ({pogacar.watts_per_kg} W/kg, {pogacar.evidence})")

    print("\n8. Comparisons of a two-hour ride")
    facts = game.compare_ride(cce.Activity(id="hills", date=saturday, moving_time_s=7200, elevation_m=1240, avg_hr=138,
                                           avg_power=180, has_power=True))
    for f in facts:
        print(f"  {f.text}{' (estimate)' if f.estimate else ''}\n    {f.formula}. {f.source}")

    averages = league()
    print("\nEight simulated weeks, average per week")
    for name, (tss, points) in sorted(averages.items(), key=lambda x: -x[1][1]):
        print(f"  {name:<25} {tss:4.0f} TSS  {points:4.0f} points")
    return {"week": week, "table": table, "crowns": crowns, "achievements": won, "museum": rooms, "twin": twin,
            "comparisons": facts, "league": averages}


if __name__ == "__main__":
    main()
