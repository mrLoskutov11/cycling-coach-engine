"""Morning adaptation of one day: availability, recovery, pain and weather."""

from datetime import datetime, time, timedelta

import pytest

import cycling_coach_engine as cce
from conftest import make_context, wellness
from cycling_coach_engine.domain.weather import Forecast, HourlyWeather


@pytest.fixture
def key_day(plan):
    return next(d for d in plan.days if any(s.is_key for s in d.sessions))


@pytest.fixture
def long_day(plan):
    return next(d for d in plan.days if any(s.type == cce.WorkoutType.LONG_RIDE for s in d.sessions))


def override(day, **kw):
    return cce.Availability(kind="override", date=day.date, **kw)


def window(minutes, slot=cce.Slot.EVENING, hour=18):
    return cce.TimeWindow(slot=slot, start=time(hour), max_min=minutes)


def adapt(day, **context):
    base = make_context(day.date)
    context["availability"] = [*base.availability, *context.get("availability", [])]
    return cce.adapt_day(make_context(day.date, **context), day.model_copy(deep=True))


def forecast(day, **hour):
    start = datetime.combine(day.date, time(0))
    values = dict(temp_c=18.0) | hour
    return {day.date: Forecast(location_label="test", lat=0, lon=0, provider="synthetic", fetched_at=start,
                               hours=[HourlyWeather(time=start + timedelta(hours=h), **values) for h in range(24)])}


def test_fever_cancels_the_day_and_keeps_the_key_session_for_later(key_day):
    decision = adapt(key_day, health=[cce.HealthEntry(date=key_day.date, fever=True)])
    assert decision.sessions == [] and decision.reason_codes == ["red_flag_rest"]
    assert decision.displaced_key is not None


def test_busy_day_drops_the_session(key_day):
    decision = adapt(key_day, availability=[override(key_day, unavailable=True, note="work")])
    assert decision.sessions == [] and decision.reason_codes == ["unavailable"]


def test_session_follows_the_free_slot(key_day):
    decision = adapt(key_day, availability=[override(key_day, windows=[window(120, cce.Slot.MORNING, 7)])])
    assert "moved_slot" in decision.reason_codes
    assert decision.sessions[0].slot == cce.Slot.MORNING


def test_short_window_limits_the_duration(long_day):
    decision = adapt(long_day, availability=[override(long_day, windows=[window(60, cce.Slot.DAY, 9)])])
    assert "shortened_to_window" in decision.reason_codes
    assert decision.sessions[0].workout.duration_min <= 60


def test_key_session_that_cannot_fit_becomes_easy_and_is_handed_back(key_day):
    decision = adapt(key_day, availability=[override(key_day, windows=[window(35)])])
    assert "key_does_not_fit_window" in decision.reason_codes
    assert not decision.sessions[0].is_key and decision.displaced_key is not None


@pytest.mark.parametrize("minutes", [10, 29])
def test_window_too_short_to_train_in_cancels(key_day, minutes):
    decision = adapt(key_day, availability=[override(key_day, windows=[window(minutes)])])
    assert "no_window" in decision.reason_codes and "moved_slot" not in decision.reason_codes
    assert decision.sessions == [] and decision.displaced_key is not None


def test_too_short_preferred_slot_falls_back_to_a_usable_one(key_day):
    windows = [window(10), window(90, cce.Slot.DAY, 12)]
    decision = adapt(key_day, availability=[override(key_day, windows=windows)])
    assert "moved_slot" in decision.reason_codes and decision.sessions[0].slot == cce.Slot.DAY


def test_feeling_tired_removes_intensity(key_day):
    answer = cce.HealthEntry(date=key_day.date, kind="subjective", feeling="tired")
    decision = adapt(key_day, health=[answer])
    assert "recovery_downgrade" in decision.reason_codes
    assert decision.sessions[0].type == cce.WorkoutType.ENDURANCE


def test_amber_recovery_only_softens_targets(key_day):
    short_night = wellness(key_day.date)
    short_night[-1] = short_night[-1].model_copy(update={"sleep_secs": 4 * 3600})
    decision = adapt(key_day, wellness=short_night)
    assert "amber_soften" in decision.reason_codes and decision.alternative
    planned = key_day.sessions[0].workout
    assert max(s.power_high for s in decision.sessions[0].workout.flat_steps()) < max(
        s.power_high for s in planned.flat_steps())


def test_workout_recorded_as_painful_is_cancelled(long_day):
    pain = cce.InjuryEntry(body_area="knee", severity=3, start_date=long_day.date, provoking_activity="ride")
    decision = adapt(long_day, injuries=[pain])
    assert "provoking_activity_removed" in decision.reason_codes and decision.sessions == []


@pytest.mark.parametrize(("hour", "code"), [
    ({"temp_c": -15.0}, "weather_long_to_indoor"),
    ({"wind_ms": 25.0}, "weather_long_to_indoor"),
])
def test_bad_weather_moves_the_long_ride_indoors(long_day, hour, code):
    decision = adapt(long_day, forecasts=forecast(long_day, **hour))
    assert code in decision.reason_codes
    assert all(s.venue == cce.Venue.INDOOR for s in decision.sessions if s.type.is_ride)


def test_fine_weather_keeps_the_plan(long_day):
    decision = adapt(long_day, forecasts=forecast(long_day))
    assert decision.weather.ok and not [c for c in decision.reason_codes if c.startswith("weather")]


def test_indoor_rides_respect_the_indoor_cap(long_day):
    decision = adapt(long_day, forecasts=forecast(long_day, temp_c=-15.0))
    assert decision.sessions[0].venue == cce.Venue.INDOOR
    assert decision.sessions[0].workout.duration_min <= cce.Preferences().indoor_long_hard_max_min
