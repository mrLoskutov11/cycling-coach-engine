"""Replanning after moves, unplanned load and missed key sessions, and the explanation of a daily decision."""

from datetime import timedelta

import pytest

import cycling_coach_engine as cce
from conftest import MONDAY, availability, history, make_context, wellness
from cycling_coach_engine.engine import adjust


def planned(plan):
    return [s for d in plan.days for s in d.sessions if s.status == "planned"]


def test_move_swaps_days_without_adding_load(ctx, plan):
    source = next(s for s in planned(plan) if s.is_key)
    target = next(d.date for d in plan.days if d.date > source.date and d.sessions)
    before = sum(s.load for s in planned(plan))
    result = cce.move_session(ctx, plan, source, target)
    assert result.reason_codes
    assert source.workout.name in [s.workout.name for s in plan.day(target).sessions]
    assert sum(s.load for s in planned(plan)) <= before + 0.1


def test_move_into_the_past_is_refused_and_changes_nothing(plan):
    source = next(s for s in planned(plan) if s.date > MONDAY)
    before = [(s.id, s.date) for s in planned(plan)]
    result = cce.move_session(make_context(MONDAY + timedelta(days=1)), plan, source, MONDAY)
    assert result.reason_codes == ["move_refused_past"]
    assert result.message
    assert [(s.id, s.date) for s in planned(plan)] == before


def test_large_unplanned_ride_reduces_the_following_days(ctx, plan):
    before = sum(s.load for s in planned(plan))
    ride = cce.Activity(id="big", date=MONDAY, moving_time_s=5 * 3600, load=320, intensity=0.85, np=212,
                        has_power=True)
    context = make_context(activities=[*ctx.activities, ride])
    result = cce.after_activity(context, plan, ride, cce.analyze(ride, None, 250.0), None)
    assert result.reason_codes
    assert sum(s.load for s in planned(plan)) < before


def test_missed_key_session_is_not_stacked_onto_the_week(plan):
    key = next(s for s in planned(plan) if s.is_key)
    before = sum(s.load for s in planned(plan))
    result = cce.handle_missed(make_context(key.date), plan, key.date, [], set())
    assert result.reason_codes
    assert sum(s.load for s in planned(plan)) <= before + 0.1


def test_daily_decision_can_be_explained(plan):
    day = next(d for d in plan.days if d.sessions)
    decision = cce.adapt_day(make_context(day.date), day.model_copy(deep=True), plan=plan)
    text = cce.explanation.lines(decision)
    assert len(text) == 2 and text[1].startswith("Next: ")
    week = cce.explanation.week_lines("availability_change", [], {}, changed=True)
    assert week[0] == "Why: Available days or time changed."


def key_sessions(plan):
    return [s for s in planned(plan) if s.is_key]


def strength(plan):
    return next(s for s in planned(plan) if s.type == cce.WorkoutType.STRENGTH)


def snapshot(plan):
    return plan.model_dump()


@pytest.mark.parametrize(("change", "code"), [
    (lambda s, plan: (s, plan.week_start + timedelta(days=30)), "move_refused_other_week"),
    (lambda s, plan: (s, s.date), "move_refused_same_day"),
    (lambda s, plan: (s.model_copy(update={"status": "done"}), s.date + timedelta(days=1)), "move_refused_not_planned"),
])
def test_invalid_moves_are_refused(ctx, plan, change, code):
    source, target = change(key_sessions(plan)[0], plan)
    before = snapshot(plan)
    assert cce.move_session(ctx, plan, source, target).reason_codes == [code]
    assert snapshot(plan) == before


def test_move_to_a_busy_or_too_short_day_is_refused(plan):
    source = key_sessions(plan)[0]
    target = source.date + timedelta(days=1)
    for extra, code in ((cce.Availability(kind="override", date=target, unavailable=True), "move_refused_unavailable"),
                        (cce.Availability(kind="override", date=target, windows=[]), "move_refused_no_time")):
        context = make_context(availability=[*availability(), extra])
        assert cce.move_session(context, plan, source, target).reason_codes == [code]


def test_move_to_a_day_with_a_health_restriction_is_refused(plan):
    source = key_sessions(plan)[0]
    target = source.date + timedelta(days=1)
    ill = cce.HealthEntry(date=MONDAY, kind="illness", fever=True)
    result = cce.move_session(make_context(health=[ill]), plan, source, target)
    assert result.reason_codes == ["move_refused_health"]


def test_strength_never_moves_to_the_day_before_a_key_session(ctx, plan):
    key = next(s for s in key_sessions(plan) if s.date > MONDAY)
    before = snapshot(plan)
    result = cce.move_session(ctx, plan, strength(plan), key.date - timedelta(days=1))
    assert result.reason_codes in (["move_refused_strength_before_hard"], ["move_refused_same_day"])
    assert snapshot(plan) == before


def test_strength_can_be_swapped_for_an_easy_ride(ctx, plan):
    session = strength(plan)
    alternative = adjust.strength_alternative(ctx, session)
    result = adjust.replace_with_alternative(plan, session, alternative)
    assert result.reason_codes == ["strength_replaced_by_ride"]
    replaced = next(s for s in planned(plan) if s.id == session.id)
    assert replaced.type == cce.WorkoutType.ENDURANCE and not replaced.is_key


def test_no_bike_alternative_when_rest_is_required(plan):
    ill = cce.HealthEntry(date=MONDAY, kind="illness", fever=True)
    session = strength(plan)
    assert adjust.strength_alternative(make_context(session.date, health=[ill]), session) is None


def test_session_done_early_is_not_repeated(plan):
    later = key_sessions(plan)[-1]
    on = next(d.date for d in plan.days if d.date < later.date and any(s.type.is_ride for s in d.sessions))
    before = sum(s.load for s in planned(plan))
    assert adjust.done_early(plan, later, on).reason_codes == ["session_done_early"]
    assert later.workout.name in [s.workout.name for s in plan.day(on).sessions]
    assert sum(s.load for s in planned(plan)) == pytest.approx(before)


def test_done_early_needs_a_later_session_and_a_planned_ride(plan):
    source = key_sessions(plan)[0]
    rest = next(d.date for d in plan.days if not d.sessions)
    assert adjust.done_early(plan, source, rest).reason_codes == ["done_early_refused_no_session"]
    assert adjust.done_early(plan, source, source.date).reason_codes == ["done_early_refused_not_ahead"]


def test_third_missed_key_session_asks_to_restructure(plan):
    key = key_sessions(plan)[0]
    state = cce.TrainingState(consecutive_missed_key=2, missed_key_weekdays=[key.date.weekday()] * 2)
    context = make_context(key.date, state=state)
    result = cce.handle_missed(context, plan, key.date, [], set())
    assert "three_keys_missed_restructure" in result.reason_codes and result.restructure
    assert state.avoid_key_weekdays == [key.date.weekday()]


def test_missed_strength_is_dropped_and_a_gym_visit_counts_as_done(plan):
    session = strength(plan)
    context = make_context(session.date)
    assert "strength_missed_drop" in cce.handle_missed(context, plan.model_copy(deep=True), session.date, [], set()).reason_codes
    gym = cce.Activity(id="gym", date=session.date, type="WeightTraining", moving_time_s=3600, analyzed=True)
    cce.handle_missed(context, plan, session.date, [gym], set())
    assert next(s for s in plan.day(session.date).sessions if s.id == session.id).status == "done"


def test_unanalysed_or_empty_activity_is_not_a_miss(plan):
    key = key_sessions(plan)[0]
    for extra, code in ((dict(analyzed=False), "missed_check_deferred"),
                        (dict(data_quality="empty"), "missed_check_opaque_activity")):
        ride = cce.Activity(id="x", date=key.date, moving_time_s=60, **extra)
        result = cce.handle_missed(make_context(key.date), plan, key.date, [ride], set())
        assert result.reason_codes == [code] and key_sessions(plan)[0].status == "planned"


@pytest.mark.parametrize(("load", "intensity", "atl"), [(320, 0.9, 45), (150, 0.65, 45), (200, 0.8, 85)])
def test_extra_load_never_increases_what_follows(plan, load, intensity, atl):
    ride = cce.Activity(id="big", date=MONDAY, moving_time_s=4 * 3600, load=load, intensity=intensity,
                        np=intensity * 250, has_power=True)
    context = make_context(wellness=wellness(MONDAY, atl=atl), activities=[*history(MONDAY), ride])
    before = {d.date: sum(s.load for s in d.sessions) for d in plan.days}
    result = cce.after_activity(context, plan, ride, cce.analyze(ride, None, 250.0), None)
    assert any(c.startswith("load_response_") for c in result.reason_codes)
    assert all(sum(s.load for s in d.sessions) <= before[d.date] + 0.1 for d in plan.days if d.date <= MONDAY + timedelta(2))


def test_key_stimulus_done_early_is_not_repeated(plan):
    session = key_sessions(plan)[0]
    ride = cce.Activity(id="hard", date=MONDAY, moving_time_s=3600, load=85, intensity=0.92, np=230, has_power=True,
                        ftp_at_time=250, power_zone_secs=[900, 900, 0, 1800, 0, 0, 0],
                        intervals=[cce.ActivityInterval(duration_s=600, avg_power=250, is_work=True) for _ in range(3)])
    context = make_context(activities=[*history(MONDAY), ride])
    result = cce.after_activity(context, plan, ride, cce.analyze(ride, None, 250.0), None)
    assert "key_stimulus_done" in result.reason_codes
    assert session.workout.name not in [s.workout.name for s in planned(plan) if s.date == session.date]
