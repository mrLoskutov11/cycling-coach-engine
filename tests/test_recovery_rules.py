"""Recovery rules: illness, pain, objective signals, subjective answers and heavy recent load."""

from datetime import timedelta

import pytest

import cycling_coach_engine as cce
from conftest import MONDAY, history, make_context, wellness
from cycling_coach_engine.engine import recovery


def health(kind="illness", back=0, **kw):
    return cce.HealthEntry(date=MONDAY - timedelta(days=back), kind=kind, **kw)


def status(**context):
    return cce.assess(make_context(**context))


def today_only(**values):
    rows = wellness(MONDAY)
    rows[-1] = rows[-1].model_copy(update=values)
    return rows


@pytest.mark.parametrize(("entry", "flag", "rest", "no_intensity"), [
    (dict(fever=True), "illness_systemic", True, False),
    (dict(above_neck_only=True, fever=False), "illness_mild", False, True),
    (dict(), "illness_uncertain", True, True),
])
def test_illness_restrictions(entry, flag, rest, no_intensity):
    st = status(health=[health(**entry)])
    assert flag in st.flags and st.level == "red"
    assert (st.rest, st.no_intensity) == (rest, no_intensity)


@pytest.mark.parametrize(("severity", "level"), [(3, "amber"), (8, "red")])
def test_lifestyle_stress_raises_the_level(severity, level):
    st = status(health=[health("life_stress", severity=severity)])
    assert st.level == level and "life_stress" in st.flags


def test_first_days_after_illness_stay_easy():
    st = status(health=[health(back=5, resolved_on=MONDAY - timedelta(days=1))])
    assert "return_after_illness" in st.flags
    assert st.no_intensity and st.max_duration_min == 60


@pytest.mark.parametrize(("severity", "flag", "rest"), [
    (None, "injury_severity_unknown", True),
    (2, "injury_minor", False),
    (5, "injury_moderate", False),
    (8, "injury_severe", True),
])
def test_pain_severity(severity, flag, rest):
    st = status(injuries=[cce.InjuryEntry(body_area="knee", severity=severity, start_date=MONDAY,
                                          provoking_activity="standing sprints")])
    assert flag in st.flags and st.rest is rest
    assert recovery.pain_scenario("knee", severity).flags == [flag]


@pytest.mark.parametrize(("values", "trend"), [([2, 6], "worsening"), ([6, 2], "improving"), ([4, 4], "stable"),
                                               ([4], "single")])
def test_injury_trend(values, trend):
    observations = [{"date": MONDAY - timedelta(days=len(values) - i), "severity": v} for i, v in enumerate(values)]
    injury = cce.InjuryEntry(body_area="knee", severity=values[-1], start_date=MONDAY - timedelta(days=9),
                             observations=observations)
    assert recovery.injury_trend(injury) == trend


def test_worsening_pain_removes_intensity_and_asks_for_medical_advice():
    observations = [{"date": MONDAY - timedelta(days=3), "severity": 3}, {"date": MONDAY, "severity": 5}]
    st = status(injuries=[cce.InjuryEntry(body_area="knee", severity=5, start_date=MONDAY - timedelta(days=3),
                                          observations=observations)])
    assert st.no_intensity and st.medical_advice and st.max_duration_min == 90


@pytest.mark.parametrize(("values", "flag"), [
    (dict(sleep_secs=4 * 3600), "short_sleep"),
    (dict(sleep_secs=None, sleep_score=20), "poor_sleep_score"),
    (dict(sleep_secs=None, sleep_quality=4), "poor_sleep_score"),
])
def test_poor_sleep_is_amber(values, flag):
    st = status(wellness=today_only(**values))
    assert st.level == "amber" and flag in st.flags


@pytest.mark.parametrize(("atl", "flag", "level"), [(75, "form_low", "amber"), (90, "form_very_low", "red")])
def test_accumulated_fatigue(atl, flag, level):
    st = status(wellness=wellness(MONDAY, ctl=45, atl=atl))
    assert flag in st.flags and st.level == level


@pytest.mark.parametrize(("back", "load", "flag"), [(1, 260, "very_high_load_yesterday"),
                                                    (2, 300, "very_high_load_2d")])
def test_very_high_recent_load_removes_intensity(back, load, flag):
    ride = cce.Activity(id="big", date=MONDAY - timedelta(days=back), moving_time_s=6 * 3600, load=load)
    st = status(activities=[*history(MONDAY - timedelta(days=3)), ride])
    assert flag in st.flags and st.no_intensity


def test_subjective_answer_adjusts_but_does_not_override_bans():
    tired = status(health=[health("subjective", feeling="tired")])
    assert tired.no_intensity and "subjective_tired" in tired.flags
    bad = status(health=[health("subjective", feeling="bad")])
    assert bad.level == "red" and bad.max_duration_min == 60
    ill = status(health=[health(fever=True), health("subjective", feeling="good")])
    assert ill.rest and ill.level == "red"


def test_feeling_good_against_poor_sleep_is_reported_as_a_conflict():
    st = status(wellness=today_only(sleep_secs=4 * 3600), health=[health("subjective", feeling="good")])
    assert st.level == "green" and "signals_conflict" in st.flags


def test_recently_failed_key_session_is_a_recovery_signal():
    failed = cce.ActivityAnalysis(id="a", date=MONDAY - timedelta(days=1), outcome=cce.Outcome.FAILED,
                                  planned_is_key=True)
    st = status(analyses=[failed])
    assert "recent_key_failed" in st.flags and st.level == "amber"
    excused = failed.model_copy(update={"feedback": {"reason": "weather"}})
    assert "recent_key_failed" not in status(analyses=[excused]).flags


def test_harder_today_follows_the_restrictions():
    calm = status()
    assert recovery.harder_verdict(calm, "endurance", False)[0] == "yes"
    assert recovery.harder_verdict(calm, "recovery", False)[0] == "no"
    assert recovery.harder_verdict(calm, "recovery", True)[0] == "no"
    assert recovery.harder_verdict(status(health=[health(fever=True)]), "endurance", False)[0] == "no"
    assert recovery.harder_verdict(status(health=[health("fatigue", severity=3)]), "endurance", False)[0] == "limited"
