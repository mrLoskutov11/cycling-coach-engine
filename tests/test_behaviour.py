"""Behaviour at the edges: missing data, bad input, fatigue, illness, breaks, changed availability."""

from datetime import timedelta

import pytest
from pydantic import ValidationError

import cycling_coach_engine as cce
from conftest import MONDAY, availability, history, make_context, wellness
from cycling_coach_engine.engine import cpw, execution, library
from cycling_coach_engine.engine.safety import constrain

INTENSE = {cce.WorkoutType.SWEET_SPOT, cce.WorkoutType.THRESHOLD, cce.WorkoutType.VO2MAX, cce.WorkoutType.ANAEROBIC}


def sessions(plan):
    return [s for d in plan.days for s in d.sessions]


def test_week_has_seven_days_and_respects_availability(plan):
    assert [d.date for d in plan.days] == [MONDAY + timedelta(days=i) for i in range(7)]
    for day in plan.days:
        limit = 240 if day.date.weekday() >= 5 else 90
        assert all(s.workout.duration_min <= limit for s in day.sessions if s.type.is_ride)


def test_week_load_stays_near_target(ctx):
    result = cce.build_week(ctx, MONDAY)
    assert result.plan.planned_load <= result.factors["weekly_load_limit"] + 0.1
    assert result.reason_codes and result.explanation


@pytest.mark.parametrize("override", [
    {"ftp": None}, {"wellness": []}, {"activities": []}, {"wellness": [], "activities": [], "ftp": None},
])
def test_missing_data_still_produces_a_plan(override):
    result = cce.build_week(make_context(**override), MONDAY)
    assert len(result.plan.days) == 7


def test_missing_hrv_is_reported_as_low_confidence():
    ctx = make_context(wellness=[])
    assert cce.assess(ctx, MONDAY).confidence != "high"


def test_no_history_assumes_a_default_fitness_and_holds_growth():
    # Documented limitation: without any data the engine assumes CTL 40, so the target is 7 x 40.
    result = cce.build_week(make_context(activities=[], wellness=[]), MONDAY)
    assert {"ctl_estimated", "history_incomplete_hold_growth"} <= set(result.reason_codes)
    assert result.plan.target_load == pytest.approx(280)


def test_fever_means_rest():
    sick = cce.HealthEntry(id="h", date=MONDAY, kind="illness", fever=True)
    ctx = make_context(health=[sick])
    assert cce.assess(ctx, MONDAY).rest
    today = cce.build_week(ctx, MONDAY).plan.day(MONDAY)
    assert not [s for s in today.sessions if s.status == "planned"]


def test_severe_pain_removes_intensity():
    pain = cce.InjuryEntry(body_area="knee", severity=8, start_date=MONDAY)
    status = cce.assess(make_context(injuries=[pain]), MONDAY)
    assert status.rest or status.no_intensity


def test_low_hrv_and_high_resting_hr_are_flagged():
    ctx = make_context(wellness=wellness(MONDAY, hrv=35, rhr=62))
    assert cce.assess(ctx, MONDAY).level != "green"


def test_high_fatigue_removes_intensity_today(plan):
    ctx = make_context(wellness=wellness(MONDAY, ctl=40, atl=90, hrv=35, rhr=62))
    key_day = next(d for d in plan.days if any(s.is_key for s in d.sessions))
    ctx.today = key_day.date
    ctx.wellness = wellness(key_day.date, ctl=40, atl=90, hrv=35, rhr=62)
    decision = cce.adapt_day(ctx, key_day.model_copy(deep=True), plan=plan)
    assert decision.changed
    assert not any(s.type in INTENSE for s in decision.sessions if s.status == "planned")


def test_changed_availability_moves_or_drops_the_session(plan):
    key_day = next(d for d in plan.days if any(s.is_key for s in d.sessions))
    ctx = make_context(today=key_day.date)
    ctx.availability = [*availability(), cce.Availability(id="o", kind="override", date=key_day.date, unavailable=True)]
    decision = cce.adapt_day(ctx, key_day.model_copy(deep=True), plan=plan)
    assert decision.changed
    assert not [s for s in decision.sessions if s.status == "planned" and s.type.is_ride]


def test_missed_sessions_are_marked(plan):
    day = next(d for d in plan.days if d.sessions)
    result = cce.handle_missed(make_context(today=day.date), plan, day.date, [], set())
    assert result.reason_codes
    assert all(s.status != "planned" for s in day.sessions)


def test_return_after_a_break_is_proposed_and_easy_once_confirmed():
    ctx = make_context(activities=[a for a in history(MONDAY, 90) if a.date < MONDAY - timedelta(days=12)])
    proposal = cce.propose_return(ctx, MONDAY)
    assert proposal is not None and proposal.why == "break" and not proposal.confirmed
    ctx.state.return_protocol = proposal.model_copy(update={"confirmed": True})
    result = cce.build_week(ctx, MONDAY)
    easy_until = proposal.anchor + timedelta(days=proposal.easy_days - 1)
    assert not any(s.type in INTENSE for s in sessions(result.plan) if s.date <= easy_until)


def test_ftp_is_never_changed_by_the_engine():
    rows = wellness(MONDAY)
    for row in rows:
        row.eftp = 290.0
    ctx = make_context(wellness=rows)
    cce.build_week(ctx, MONDAY)
    assert ctx.ftp == 250.0


def test_inputs_are_not_mutated_by_planning(ctx):
    before = [a.model_dump() for a in ctx.activities], ctx.state.model_dump()
    cce.build_week(ctx, MONDAY)
    assert ([a.model_dump() for a in ctx.activities], ctx.state.model_dump()) == before


def stream(workout, ftp, factor):
    times, watts = [], []
    for step in workout.flat_steps():
        for _ in range(step.duration_s):
            times.append(len(times))
            watts.append(step.mean_power * ftp * (factor if step.work else 1.0))
    return cce.recorded_series(times, watts)


@pytest.fixture
def intervals():
    return library.build(library.BuildRequest(kind=cce.WorkoutType.THRESHOLD, duration_min=75))


def test_intervals_on_target_are_followed(intervals):
    result = cce.evaluate(intervals, stream(intervals, 250, 1.0), 250)
    assert result.status == "followed" and result.hits == result.total > 0


def test_under_target_intervals_are_not_credited(intervals):
    result = cce.evaluate(intervals, stream(intervals, 250, 0.85), 250)
    assert result.status in ("missed", "partly") and result.hits < result.total


@pytest.mark.parametrize("time, watts", [([], []), ([0, 1], [200]), ([0, 1, 2], [None, None, None])])
def test_unusable_power_is_not_rated(intervals, time, watts):
    result = cce.evaluate(intervals, execution.recorded_series(time, watts), 250)
    assert result is None or result.status == "not_followed"


def test_zero_power_recording_is_not_a_success(intervals):
    result = cce.evaluate(intervals, execution.recorded_series(list(range(4000)), [0] * 4000), 250)
    assert result is None or result.hits == 0


def test_analysis_without_power_does_not_claim_interval_success(plan):
    session = next(s for s in sessions(plan) if s.is_key and s.workout.items)
    ride = cce.Activity(id="x", date=session.date, moving_time_s=session.workout.duration_min * 60, has_hr=True,
                        avg_hr=140, load=70)
    analysis = cce.analyze(ride, session, 250)
    assert analysis.interval_execution is None


def test_invalid_workout_and_input_values_are_rejected():
    with pytest.raises(ValidationError):
        cce.Step(duration_s=0)
    with pytest.raises(ValidationError):
        cce.Step(duration_s=60, power_low=0.9, power_high=0.5)
    with pytest.raises(ValidationError):
        cce.Step(duration_s=60, power_low=-0.1)
    with pytest.raises(ValidationError):
        cce.InjuryEntry(body_area="knee", severity=11, start_date=MONDAY)


def test_load_units():
    hour_at_ftp = cce.Workout(name="x", kind=cce.WorkoutType.THRESHOLD,
                              items=[cce.Step(duration_s=3600, power_low=1.0, power_high=1.0)])
    assert hour_at_ftp.planned_load() == pytest.approx(100)


def test_critical_power_recovers_a_known_curve():
    cp, w_prime = 250.0, 20_000.0
    model = cpw.fit([(t, cp + w_prime / t) for t in (180, 300, 720, 1200)])
    assert model.cp == pytest.approx(cp, abs=0.5)
    assert model.w_prime == pytest.approx(w_prime, rel=0.01)


def test_critical_power_needs_enough_data():
    assert cpw.fit([(180, 350.0)]) is None


def test_health_restriction_applies_to_single_assignments(plan):
    session = next(s for s in sessions(plan) if s.is_key)
    sick = cce.HealthEntry(id="h", date=session.date, kind="illness", fever=True)
    assert constrain(make_context(today=session.date, health=[sick]), session) is None
