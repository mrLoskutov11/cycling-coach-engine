"""The game layer: following the own plan wins, doing more or ignoring the engine never does."""

import ast
from datetime import datetime, timedelta
from pathlib import Path

import pytest

import cycling_coach_engine as cce
from conftest import MONDAY, make_context, wellness
from cycling_coach_engine import game
from cycling_coach_engine.game.plan import BaselineDay, PlannedSession
from cycling_coach_engine.game.week import CRIT_BONUS

K = cce.WorkoutType
SUNDAY, NEXT_MONDAY = MONDAY + timedelta(days=6), MONDAY + timedelta(days=7)


def day(n):
    return MONDAY + timedelta(days=n)


def session(load, kind=K.ENDURANCE, n=0):
    return PlannedSession(id=f"s{n}", kind=kind, name=kind.value, load=load, is_key=kind.is_key)


def target(n, load=0.0, kind=K.ENDURANCE, before=None, **flags):
    return game.DayTarget(date=day(n), sessions=(session(load, kind, n),) if load else (),
                          load_before=load if before is None else before, **flags)


def week_of(*targets):
    return game.WeekBaseline(week_start=MONDAY, days=tuple(
        BaselineDay(date=t.date, sessions=(t.sessions if t.load == t.load_before else (session(t.load_before, K.THRESHOLD),)))
        for t in targets))


def ride(n, load, ident="a", **extra):
    values = dict(id=f"{n}{ident}", date=day(n), moving_time_s=3600, load=load, intensity=0.7, has_power=True) | extra
    return cce.Activity(**values)


def follow(targets):
    return [ride(t.date.toordinal() - MONDAY.toordinal(), t.load) for t in targets if t.load]


def points(t, load, **extra):
    n = (t.date - MONDAY).days
    return game.score_day(t, game.day_actual(t, [ride(n, load, **extra)] if load else []))


def play(targets, activities, today=NEXT_MONDAY, baseline=None, **extra):
    return game.play_week(baseline or week_of(*targets), targets, activities, today=today, **extra)


NORMAL = [target(0), target(1, 92, K.THRESHOLD), target(2, 44), target(3, 44), target(4), target(5, 90),
          target(6, 110, K.LONG_RIDE)]
EASED = target(1, 44, before=92, eased=True, protected=True, intensity_allowed=False)
ILL = target(1, before=92, eased=True, protected=True, intensity_allowed=False)


# ---------- points of a day ----------

def test_planned_rest_is_a_full_day():
    score = points(target(0), 0)
    assert (score.points, score.reason_codes) == (100, ("rest_kept",))


@pytest.mark.parametrize("t", [target(0), target(1, 44), target(1, 92, K.THRESHOLD), target(1, 250, K.LONG_RIDE), EASED, ILL,
                               target(1, 94, before=110, eased=True)])
def test_more_than_planned_never_adds_and_finally_costs_everything(t):
    done = points(t, t.load).points
    beyond = [points(t, t.load + extra).points for extra in range(0, 600, 3)]
    assert done == 100
    assert beyond == sorted(beyond, reverse=True)
    assert beyond[-1] == 0


@pytest.mark.parametrize("t", [EASED, ILL, target(1, 94, before=110, eased=True), target(1, 20, before=35, eased=True)])
def test_ignoring_the_easing_never_beats_listening(t):
    assert points(t, t.load).points == 100
    assert points(t, t.load_before).points == 0


def test_riding_the_cancelled_session_is_worth_nothing():
    assert points(EASED, 92).points == 0
    assert points(EASED, 92).reason_codes == ("easing_ignored",)
    assert points(ILL, 25).points == 0


def test_hard_ride_on_a_day_without_intensity_scores_zero_even_at_the_right_load():
    score = points(EASED, 44, intensity=0.95)
    assert (score.points, score.reason_codes) == (0, ("intensity_ban_ignored",))


@pytest.mark.parametrize("load", [0, 10, 44])
def test_illness_and_injury_do_not_take_points(load):
    assert points(EASED, load).points == 100


def test_noticeable_excess_lowers_and_a_shortfall_is_proportional():
    t = target(1, 60)
    assert points(t, 69).points == 100
    assert 0 < points(t, 90).points < 100
    assert points(t, 25.5).points == 50


def test_right_load_without_the_key_work_is_not_a_full_day():
    t = target(1, 92, K.THRESHOLD)
    a = ride(1, 92)
    easy = cce.ActivityAnalysis(id=a.id, date=a.date, outcome=cce.Outcome.FAILED, planned_is_key=True)
    good = easy.model_copy(update={"outcome": cce.Outcome.COMPLETED})
    assert game.score_day(t, game.day_actual(t, [a], [easy])).points == 80
    assert game.score_day(t, game.day_actual(t, [a], [good])).points == 100


# ---------- what was done ----------

def test_duplicates_are_counted_once_in_any_order():
    t = target(1, 60)
    start = datetime(2031, 3, 4, 18)
    bike = ride(1, 60, "bike", start_time=start)
    watch = ride(1, 55, "watch", start_time=start + timedelta(minutes=2), has_power=False)
    for records in ([bike, watch, bike], [watch, bike]):
        actual = game.day_actual(t, records)
        assert (actual.load, actual.activity_ids) == (60, ("1bike",))
    unstamped = [ride(1, 60, "x"), ride(1, 60, "y")]
    assert game.day_actual(t, unstamped).load == 60


def test_two_rides_in_a_day_add_up_and_a_day_total_does_not_repeat_them():
    t = target(1, 60)
    rides = [ride(1, 30, "am", start_time=datetime(2031, 3, 4, 7)), ride(1, 30, "pm", start_time=datetime(2031, 3, 4, 18))]
    total = ride(1, 60, "sum", derived_from="wellness_day_load", moving_time_s=0)
    assert game.day_actual(t, [*rides, total]).load == 60


@pytest.mark.parametrize(("extra", "expected"), [
    ({"moving_time_s": 3600}, 35), ({"moving_time_s": 1200, "elapsed_time_s": 3600}, 35), ({"moving_time_s": 0}, 35),
    ({"moving_time_s": 1800}, 17.5)])
def test_strength_without_power_gets_the_nominal_load_of_the_plan(extra, expected):
    t = target(2, 35, K.STRENGTH)
    gym = cce.Activity(id="gym", date=day(2), type="WeightTraining", load=None, **extra)
    assert game.day_actual(t, [gym]).load == expected


def test_ride_without_a_known_load_is_no_data_not_a_miss():
    t = target(1, 60)
    for a in (ride(1, None, intensity=None), ride(1, 60, data_quality="empty"), ride(1, float("nan"), intensity=None)):
        score = game.score_day(t, game.day_actual(t, [a]))
        assert (score.points, score.reason_codes) == (None, ("no_data",))
    assert game.day_actual(t, [ride(1, None, intensity=0.8)]).load == 64


# ---------- boss ----------

def test_following_the_plan_beats_the_boss():
    boss = play(NORMAL, follow(NORMAL)).boss
    assert boss.status == "beaten" and boss.health == boss.full_health == boss.damage == 380
    assert boss.shields == 2
    assert [h.reason_code for h in boss.hits].count("critical_hit") == 2
    assert boss.hits[0].damage == 92 * (1 + CRIT_BONUS)


def test_no_damage_beyond_the_plan():
    honest = play(NORMAL, follow(NORMAL)).boss
    greedy = play(NORMAL, [a.model_copy(update={"load": a.load * 3}) for a in follow(NORMAL)]).boss
    assert greedy.damage == honest.damage and greedy.hits == honest.hits


def test_easing_weakens_the_boss_by_the_same_amount():
    targets = [NORMAL[0], EASED, *NORMAL[2:]]
    boss = play(targets, follow(targets)).boss
    assert boss.full_health - boss.health == 92 - 44
    assert boss.status == "beaten"


def test_ignored_easing_deals_no_damage():
    targets = [NORMAL[0], EASED, *NORMAL[2:]]
    rides = [a if a.date != day(1) else ride(1, 92) for a in follow(targets)]
    assert day(1) not in {h.date for h in play(targets, rides).boss.hits}
    slightly_over = [a if a.date != day(1) else ride(1, 56) for a in rides]
    hit = next(h for h in play(targets, slightly_over).boss.hits if h.date == day(1))
    assert 0.9 * 44 < hit.damage < 44


def test_shields_cover_one_missed_easy_day_but_not_a_key_one():
    rides = follow(NORMAL)
    easy = play(NORMAL, [a for a in rides if a.date != day(5)]).boss
    assert easy.status == "beaten" and easy.blocked == (day(5),)
    key = play(NORMAL, [a for a in rides if a.date != day(6)]).boss
    assert key.status == "escaped" and not key.blocked
    lazy = play(NORMAL, [a for a in rides if a.date not in (day(2), day(3), day(5))]).boss
    assert len(lazy.blocked) == 1 and lazy.status == "escaped"


def test_week_cancelled_by_illness_is_not_a_defeat():
    targets = [target(n, before=t.load, eased=bool(t.load), protected=True, intensity_allowed=False)
               for n, t in enumerate(NORMAL)]
    week = play(targets, [], baseline=week_of(*NORMAL))
    assert week.boss.status == "stood_down"
    assert game.league_points(week) == 700


def test_week_with_nothing_planned_has_no_boss():
    targets = [target(n) for n in range(7)]
    week = play(targets, [])
    assert week.boss.status == "no_boss" and week.boss.health == 0
    assert not game.trophies([week])


def test_boss_escapes_only_when_the_week_is_over():
    assert play(NORMAL, [], today=SUNDAY).boss.status == "fighting"
    assert play(NORMAL, []).boss.status == "escaped"


def test_today_is_open_and_future_days_are_not_judged():
    week = play(NORMAL, [], today=day(1))
    assert [d.score.points for d in week.days] == [100, None]
    assert week.days[1].score.open and not week.final
    assert play(NORMAL, follow(NORMAL[:2]), today=day(1)).boss.damage == 115


def test_day_without_a_stored_decision_is_judged_by_the_original_plan():
    week = play(NORMAL[2:], follow(NORMAL), baseline=week_of(*NORMAL))
    assert week.days[1].target.reason_codes == ("target_from_plan",) and week.days[1].score.points == 100
    assert week.boss.status == "beaten"


def test_day_without_sync_is_not_a_miss():
    rides = [a for a in follow(NORMAL) if a.date != day(6)]
    week = play(NORMAL, rides, no_data={day(6)})
    assert week.days[6].score.points is None
    assert week.boss.status == "beaten" and "day_without_data" in week.boss.reason_codes


# ---------- the engine's own plan ----------

def engine_week(ctx):
    plan = cce.build_week(ctx, MONDAY).plan
    return plan, game.take_baseline(plan)


def decide(plan, d, **kwargs):
    return cce.adapt_day(make_context(d, **kwargs), plan.day(d), plan=plan)


def test_baseline_survives_changes_of_the_plan(ctx):
    plan, baseline = engine_week(ctx)
    before = baseline.load
    assert before == plan.planned_load
    for d in plan.days:
        d.sessions = []
    assert baseline.load == before


def test_bad_morning_gives_an_eased_target_measured_from_the_original_session(ctx):
    plan, baseline = engine_week(ctx)
    key = next(d for d in plan.days if any(s.type in (K.THRESHOLD, K.VO2MAX, K.SWEET_SPOT) for s in d.sessions))
    original = key.load
    decision = decide(plan, key.date, wellness=wellness(key.date, hrv=35, rhr=62))
    t = game.day_target(key, decision, baseline=baseline)
    assert t.eased and t.protected and not t.intensity_allowed
    assert t.load_before == original > t.load
    key.sessions = decision.sessions  # the application writes the morning version back
    again = game.day_target(key, decide(plan, key.date, wellness=wellness(key.date, hrv=35, rhr=62)), baseline=baseline)
    assert (again.load_before, again.load) == (t.load_before, t.load)


def test_lack_of_time_is_not_an_easing(ctx):
    plan, _ = engine_week(ctx)
    busy = next(d for d in plan.days if d.sessions)
    override = cce.Availability(kind="override", date=busy.date, unavailable=True)
    t = game.day_target(busy, decide(plan, busy.date, availability=[*ctx.availability, override]))
    assert not t.sessions and not t.eased and not t.protected and t.intensity_allowed
    assert points(t, 0).points == 100


def test_easing_by_replanning_is_measured_from_the_baseline(ctx):
    plan, baseline = engine_week(ctx)
    big = cce.Activity(id="big", date=MONDAY, moving_time_s=5 * 3600, load=320, intensity=0.85, np=212, has_power=True)
    loaded = make_context(activities=[*ctx.activities, big])
    result = cce.after_activity(loaded, plan, big, cce.analyze(big, None, 250.0), None)
    d = min(result.touched_dates)
    decision = decide(plan, d)
    t = game.day_target(plan.day(d), decision, baseline=baseline, replanned=result.reason_codes)
    first = next(x.load for x in baseline.days if x.date == d)
    assert t.eased and t.load_before == first > t.load
    assert points(t, first).points == 0


def test_key_session_moved_after_a_miss_can_still_win_the_week():
    def fit(today):
        rides = [cce.Activity(id=f"h{n}", date=today - timedelta(days=n), moving_time_s=3600, load=70, intensity=0.68,
                              np=170, has_power=True) for n in range(1, 43) if n % 7 not in (0, 3)]
        return make_context(today, wellness=wellness(today, ctl=55, atl=55), activities=rides)

    plan, baseline = engine_week(fit(MONDAY))
    targets, rides, missed = [], [], None
    for n in range(7):
        d = day(n)
        context = fit(d)
        t = game.day_target(plan.day(d), cce.adapt_day(context, plan.day(d), plan=plan), baseline=baseline)
        targets.append(t)
        if missed is None and t.key_load:
            missed = d
            assert "key_moved" in cce.handle_missed(context, plan, d, [], set()).reason_codes
            continue
        rides += [ride(n, t.load)] if t.load else []
    week = play(targets, rides, baseline=baseline)
    moved = next(x for x in week.days if x.target.moved_key)
    assert moved.target.date > missed and moved.score.points == 100
    assert week.boss.health <= week.boss.full_health == baseline.load
    assert week.boss.status == "beaten"
    assert next(x for x in week.days if x.target.date == missed).score.points == 0
    assert "second_chance" in {a.code for a in game.achievements([week])}


def test_rebuilt_week_keeps_its_past(ctx):
    plan, baseline = engine_week(ctx)
    rebuilt = plan.model_copy(deep=True)
    for d in rebuilt.days:
        d.sessions = []
    new = game.rebase(baseline, rebuilt, day(3))
    assert new.days[:3] == baseline.days[:3] and all(not d.sessions for d in new.days[3:])
    assert game.rebase(new, rebuilt, day(3)) == new
    with pytest.raises(ValueError):
        game.rebase(baseline, cce.build_week(make_context(NEXT_MONDAY), NEXT_MONDAY).plan, NEXT_MONDAY)


def test_target_needs_the_decision_of_the_same_day(ctx):
    plan, _ = engine_week(ctx)
    with pytest.raises(ValueError):
        game.day_target(plan.days[0], decide(plan, day(1)))


# ---------- recalculation and late rides ----------

def test_recalculation_changes_nothing():
    rides = follow(NORMAL)
    first = play(NORMAL, rides)
    assert play(list(reversed(NORMAL)), [*reversed(rides), *rides], baseline=week_of(*NORMAL)) == first
    assert game.achievements([first, first]) == game.achievements([first])
    assert game.trophies([first, first]) == game.trophies([first])


def test_watch_and_gym_are_different_workouts():
    start = datetime(2031, 3, 5, 18)
    both = [ride(2, 30, start_time=start), cce.Activity(id="gym", date=day(2), type="Workout", start_time=start, moving_time_s=3600)]
    actual = game.day_actual(target(2, 65), both)
    assert actual.load == 65
    walk = cce.Activity(id="walk", date=day(2), type="Walk", moving_time_s=1800)
    assert game.day_actual(target(2, 65), [*both, walk]).complete


def test_late_ride_repairs_the_week():
    rides = follow(NORMAL)
    assert play(NORMAL, rides[:-1]).boss.status == "escaped"
    assert play(NORMAL, rides).boss.status == "beaten"


# ---------- league ----------

def test_strong_and_weak_riders_who_follow_their_plans_are_equal():
    weak = [t.model_copy(update={"sessions": tuple(s.model_copy(update={"load": s.load / 3}) for s in t.sessions),
                                 "load_before": t.load_before / 3}) for t in NORMAL]
    strong_week, weak_week = play(NORMAL, follow(NORMAL)), play(weak, follow(weak))
    assert game.league_points(strong_week) == game.league_points(weak_week) == 700
    assert weak_week.boss.status == strong_week.boss.status == "beaten"


def test_riding_more_or_ignoring_the_engine_loses_to_following_the_plan():
    targets = [NORMAL[0], EASED, *NORMAL[2:]]
    honest = follow(targets)
    best = game.league_points(play(targets, honest))
    assert best == 700
    ignoring = [a if a.date != day(1) else ride(1, 92) for a in honest]
    assert game.league_points(play(targets, ignoring)) <= best - 200
    for factor in (1.3, 1.6, 3):
        assert game.league_points(play(targets, [a.model_copy(update={"load": a.load * factor}) for a in honest])) < best
    extra = [*honest, ride(0, 80), ride(4, 80)]
    assert game.league_points(play(targets, extra)) < best


def test_rest_days_do_not_feed_a_rider_who_skips_everything():
    assert game.league_points(play(NORMAL, [])) == 0


def test_health_is_invisible_in_the_league():
    targets = [NORMAL[0], ILL, *NORMAL[2:]]
    ill = play(targets, follow(targets), baseline=week_of(*NORMAL))
    well = play(NORMAL, follow(NORMAL))
    rows = game.league_table([("Ada", game.league_points(ill)), ("Bo", game.league_points(well))])
    assert rows[0].points == rows[1].points and rows[0].place == rows[1].place == 1
    assert set(game.LeagueRow.model_fields) == {"place", "name", "points"}
    assert set(game.Crown.model_fields) == {"kind", "holders", "percent", "reason_code"}


def test_ties_and_missing_points():
    rows = game.league_table([("Cy", None), ("Di", 500), ("Bo", 700), ("Ada", 700), ("Ada", 0)])
    assert [(r.place, r.name, r.points) for r in rows] == [
        (1, "Ada", 700), (1, "Bo", 700), (3, "Di", 500), (4, "Ada", 0), (None, "Cy", None)]
    assert game.league_table([]) == ()


def test_few_missing_days_are_averaged_and_many_leave_the_rider_unranked():
    rides = follow(NORMAL)
    assert game.league_points(play(NORMAL, rides, no_data={day(1)})) == 700
    assert game.league_points(play(NORMAL, rides, no_data={day(1), day(2), day(3)})) is None
    assert game.league_points(play(NORMAL, rides, today=MONDAY)) is None


def test_strava_rides_never_reach_the_league():
    hidden = [a.model_copy(update={"source": "STRAVA"}) for a in follow(NORMAL)]
    week = play(NORMAL, hidden)
    assert week.boss.status == "beaten"  # the rider may see it
    assert game.league_points(week) is None


# ---------- crowns ----------

def efforts(ident, n, best, **extra):
    return game.RideEfforts(activity_id=ident, date=day(n), efforts=best, **extra)


def crowns(**riders):
    return {c.kind.value: c for c in game.award_crowns(riders, MONDAY, SUNDAY)}


def test_weaker_rider_takes_the_crown_by_own_progress():
    won = crowns(strong=[efforts("a", -9, {300: 400}), efforts("b", 2, {300: 396})],
                 weak=[efforts("c", -9, {300: 200}), efforts("d", 3, {300: 210})])
    assert (won["five_minutes"].holders, won["five_minutes"].percent) == (("weak",), 105)
    assert won["sprint"].holders == () and won["sprint"].reason_code == "crown_vacant"


def test_no_record_no_crown_and_duplicates_do_not_make_one():
    only = efforts("a", 2, {300: 400})
    copy = efforts("b", 2, {300: 380})
    assert crowns(x=[only, copy, only])["five_minutes"].holders == ()
    codes = {a.reason_code for a in game.crown_attempts([only], MONDAY, SUNDAY)}
    assert codes == {"no_earlier_record", "no_data"}


def test_crowns_are_closed_when_intensity_is_not_allowed():
    rides = [efforts("a", -9, {300: 200}), efforts("b", 2, {300: 300}, intensity_allowed=False)]
    public = crowns(x=rides)["five_minutes"]
    assert public == crowns(x=rides[:1])["five_minutes"]  # friends cannot tell a closed day from a missing ride
    assert "crowns_closed" in {a.reason_code for a in game.crown_attempts(rides, MONDAY, SUNDAY)}


def test_crowns_are_shared_skip_strava_and_ignore_impossible_numbers():
    pair = [efforts("a", -9, {10: 500}), efforts("b", 2, {10: 500})]
    hidden = [efforts("a", -9, {10: 500}), efforts("b", 2, {10: 900}, shareable=False)]
    won = crowns(x=pair, y=pair, z=hidden)["sprint"]
    assert won.holders == ("x", "y") and won.percent == 100
    assert efforts("c", 1, {0: 5, 10: float("nan"), 300: -1, 1200: 200}).efforts == {1200: 200}


# ---------- collection ----------

def test_collection_grows_without_streaks():
    def shifted(k, played):
        move = timedelta(weeks=k)
        days = tuple(d.model_copy(update={"target": d.target.model_copy(update={"date": d.target.date + move})})
                     for d in played.days)
        return played.model_copy(update={"week_start": MONDAY + move, "days": days})

    good, lost = play(NORMAL, follow(NORMAL)), play(NORMAL, [])
    weeks = [shifted(2 * k, good) for k in range(10)] + [shifted(2 * k + 1, lost) for k in range(10)]
    earned = {a.code: a.earned_on for a in game.achievements(weeks)}
    assert len(game.trophies(weeks)) == 10
    assert earned["first_boss"] == SUNDAY and earned["ten_bosses"] == SUNDAY + timedelta(weeks=18)
    assert earned["on_target_week"] == SUNDAY and "ten_rests" in earned


def test_open_week_gives_nothing_yet():
    week = play(NORMAL, follow(NORMAL), today=SUNDAY)
    assert week.boss.status == "beaten" and not game.trophies([week]) and not game.achievements([week])


def test_museum_shows_what_was_replaced_when_and_why(ctx):
    plan, _ = engine_week(ctx)
    key = next(d for d in plan.days if any(s.type in (K.THRESHOLD, K.VO2MAX, K.SWEET_SPOT) for s in d.sessions))
    name = next(s.workout.name for s in key.sessions if s.is_key)
    assert game.exhibits(key, decide(plan, key.date).sessions, ()) == ()
    decision = decide(plan, key.date, wellness=wellness(key.date, hrv=35, rhr=62))
    shown = game.exhibits(key, decision.sessions, decision.reason_codes, decision.explanation)
    assert [(e.date, e.workout) for e in shown] == [(key.date, name)]
    assert "recovery_downgrade" in shown[0].reason_codes and shown[0].replaced_by and shown[0].explanation
    assert game.museum([*shown, *shown]) == shown
    ill = cce.HealthEntry(date=key.date, severity=8, fever=True)
    rest = decide(plan, key.date, health=[ill])
    assert all(e.replaced_by is None for e in game.exhibits(key, rest.sessions, rest.reason_codes))


# ---------- twin and comparisons ----------

def test_twin_is_the_closest_published_effort():
    pro = next(p for p in game.PRO_EFFORTS if p.seconds == 313)
    twin = game.pro_twin(efforts("a", 0, {10: 500, 300: pro.watts_per_kg * 70}), 70)
    assert twin.effort == pro and twin.percent == 100 and twin.held_s == 300
    assert game.held_line(efforts("a", 0, {10: 1200, 60: 500}), 70, pro) == "You were Mathieu van der Poel for 60 seconds"
    assert game.held_seconds(efforts("a", 0, {10: 100}), 70, pro) == 0


@pytest.mark.parametrize(("best", "weight", "code"), [
    ({}, 70, "no_data"), ({300: 300}, None, "no_weight"), ({300: 300}, 0, "no_weight"), ({180: 300}, 70, "no_comparable_duration")])
def test_twin_says_when_there_is_no_data(best, weight, code):
    twin = game.pro_twin(efforts("a", 0, best), weight)
    assert twin.effort is None and twin.reason_code == code


def test_every_pro_figure_has_a_source_and_a_label():
    for p in game.PRO_EFFORTS:
        assert p.source.startswith("https://") and p.evidence in ("ride data", "estimate", "rider's words")
        assert "howtoturnpro" not in p.source


def test_comparisons_match_a_hand_calculation():
    a = ride(0, 80, moving_time_s=7200, elevation_m=1240, avg_hr=138, avg_power=180)
    by = {c.code: c for c in game.compare_ride(a)}
    assert by["everest"].value == pytest.approx(0.14)
    assert by["blue_whale"].value == 34.5 and by["blue_whale"].estimate
    assert by["elephant"].value == 22.0
    assert all(c.formula and c.source for c in by.values())
    empty = game.compare_ride(cce.Activity(id="x", date=MONDAY, moving_time_s=3600, avg_power=150))
    assert all(c.value is None and c.text.endswith("no data") for c in empty)


# ---------- purity ----------

def test_game_has_no_clock_randomness_or_io():
    banned_modules = {"random", "os", "io", "pathlib", "socket", "urllib", "http", "time", "uuid", "secrets", "subprocess"}
    banned_calls = {"now", "today", "utcnow", "open", "new_id"}
    for path in Path(game.__file__).parent.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                assert not {a.name.split(".")[0] for a in node.names} & banned_modules, path.name
            if isinstance(node, ast.ImportFrom):
                assert (node.module or "").split(".")[0] not in banned_modules, path.name
            if isinstance(node, ast.Call):
                name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
                assert name not in banned_calls, path.name
