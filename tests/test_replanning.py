"""Replanning after moves, unplanned load and missed key sessions, and the explanation of a daily decision."""

from datetime import timedelta

import cycling_coach_engine as cce
from conftest import MONDAY, make_context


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
